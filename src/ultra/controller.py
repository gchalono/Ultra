"""Durable task ledger and capability-checked state transitions.

SQLite is the authoritative source of truth. Each command writes its state
mutation and append-only event in one transaction. This is a compact controller
kernel; it does not provide OS-level isolation or Git integration.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable


class ControllerError(Exception):
    """Base class for deterministic controller rejections."""


class Unauthorized(ControllerError):
    pass


class Conflict(ControllerError):
    pass


class InvalidTransition(ControllerError):
    pass


class NotFound(ControllerError):
    pass


@dataclass(frozen=True)
class Principal:
    """Opaque in-process authenticated session handle."""

    _token: str


class Controller:
    """SQLite-backed controller with explicit grants and candidate-bound verification."""

    SCHEMA_VERSION = 1
    CAPABILITIES = {
        "actor.create", "objective.create", "task.propose", "task.authorize",
        "task.execute", "task.submit", "task.verify", "task.commit", "task.cancel", "authority.delegate",
        "authority.revoke",
    }
    STATES = {"DRAFT", "AUTHORIZED", "EXECUTING", "IMPLEMENTED", "VERIFYING",
              "VERIFIED", "COMMITTED", "FAILED_CANDIDATE", "FAILED_INFRA", "CANCELLED", "ABSTAINED"}

    def __init__(self, database: str | Path):
        self.database = str(database)
        self._sessions: dict[str, str] = {}
        self._conn = sqlite3.connect(self.database, isolation_level=None, timeout=15)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys=ON")
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=FULL")
        self._migrate()

    def close(self) -> None:
        self._conn.close()
        self._sessions.clear()

    def _migrate(self) -> None:
        self._conn.executescript("""
        CREATE TABLE IF NOT EXISTS schema_meta(version INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS organizations(
          id TEXT PRIMARY KEY, name TEXT NOT NULL, version INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS actors(
          org_id TEXT NOT NULL REFERENCES organizations(id), id TEXT NOT NULL,
          role TEXT NOT NULL, secret_hash TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1,
          PRIMARY KEY(org_id,id));
        CREATE TABLE IF NOT EXISTS grants(
          id TEXT PRIMARY KEY, org_id TEXT NOT NULL REFERENCES organizations(id),
          actor_id TEXT NOT NULL, capability TEXT NOT NULL, task_id TEXT,
          parent_id TEXT REFERENCES grants(id), expires_at INTEGER, revoked INTEGER NOT NULL DEFAULT 0,
          delegable INTEGER NOT NULL DEFAULT 0,
          FOREIGN KEY(org_id,actor_id) REFERENCES actors(org_id,id));
        CREATE TABLE IF NOT EXISTS objectives(
          id TEXT PRIMARY KEY, org_id TEXT NOT NULL REFERENCES organizations(id),
          title TEXT NOT NULL, version INTEGER NOT NULL DEFAULT 1);
        CREATE TABLE IF NOT EXISTS tasks(
          id TEXT PRIMARY KEY, org_id TEXT NOT NULL REFERENCES organizations(id),
          objective_id TEXT NOT NULL REFERENCES objectives(id), title TEXT NOT NULL,
          spec TEXT NOT NULL, spec_version INTEGER NOT NULL DEFAULT 1,
          status TEXT NOT NULL, version INTEGER NOT NULL DEFAULT 0,
          executor_id TEXT, candidate_id TEXT, candidate TEXT,
          verification_id TEXT, created_by TEXT NOT NULL,
          FOREIGN KEY(org_id,created_by) REFERENCES actors(org_id,id));
        CREATE TABLE IF NOT EXISTS dependencies(
          task_id TEXT NOT NULL REFERENCES tasks(id), depends_on TEXT NOT NULL REFERENCES tasks(id),
          PRIMARY KEY(task_id,depends_on), CHECK(task_id<>depends_on));
        CREATE TABLE IF NOT EXISTS verifications(
          id TEXT PRIMARY KEY, org_id TEXT NOT NULL REFERENCES organizations(id),
          task_id TEXT NOT NULL REFERENCES tasks(id), candidate_id TEXT NOT NULL,
          spec_version INTEGER NOT NULL, environment_id TEXT NOT NULL, outcome TEXT NOT NULL,
          evidence TEXT NOT NULL, verifier_id TEXT NOT NULL, created_at INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS events(
          seq INTEGER PRIMARY KEY AUTOINCREMENT, org_id TEXT NOT NULL,
          command_id TEXT NOT NULL, actor_id TEXT NOT NULL, event_type TEXT NOT NULL,
          payload TEXT NOT NULL, created_at INTEGER NOT NULL,
          UNIQUE(org_id,command_id));
        CREATE TABLE IF NOT EXISTS commands(
          org_id TEXT NOT NULL, command_id TEXT NOT NULL, result TEXT NOT NULL,
          PRIMARY KEY(org_id,command_id));
        """)
        row = self._conn.execute("SELECT version FROM schema_meta LIMIT 1").fetchone()
        if row is None:
            self._conn.execute("INSERT INTO schema_meta(version) VALUES (?)", (self.SCHEMA_VERSION,))
        elif row["version"] != self.SCHEMA_VERSION:
            raise ControllerError(f"unsupported schema version {row['version']}")

    @staticmethod
    def _digest(secret: str) -> str:
        return hashlib.sha256(secret.encode()).hexdigest()

    def bootstrap(self, org_id: str, name: str, actor_id: str, role: str,
                  secret: str) -> Principal:
        """Create an organization and its first authenticated controller identity."""
        if not secret:
            raise ValueError("secret must not be empty")
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            self._conn.execute("INSERT INTO organizations(id,name) VALUES (?,?)", (org_id,name))
            self._conn.execute("INSERT INTO actors(org_id,id,role,secret_hash) VALUES (?,?,?,?)",
                               (org_id,actor_id,role,self._digest(secret)))
            for cap in sorted(self.CAPABILITIES):
                self._conn.execute("INSERT INTO grants(id,org_id,actor_id,capability,delegable) VALUES (?,?,?,?,1)",
                                   (secrets.token_hex(16),org_id,actor_id,cap))
            self._finish(org_id,actor_id,"bootstrap","organization.bootstrapped",{"name":name,"actor_id":actor_id})
            self._conn.commit()
        except Exception:
            self._conn.rollback()
            raise
        return self.authenticate(org_id, actor_id, secret)

    def authenticate(self, org_id: str, actor_id: str, secret: str) -> Principal:
        row = self._conn.execute("SELECT secret_hash,active FROM actors WHERE org_id=? AND id=?",
                                 (org_id,actor_id)).fetchone()
        if row is None or not row["active"] or not secrets.compare_digest(
                row["secret_hash"], self._digest(secret)):
            raise Unauthorized("invalid actor credentials")
        token = secrets.token_urlsafe(32)
        self._sessions[token] = f"{org_id}\0{actor_id}"
        return Principal(token)

    def provision_actor(self, principal: Principal, actor_id: str, role: str,
                        secret: str, capabilities: list[str], command_id: str) -> None:
        org, actor = self._identity(principal)
        self._require(org, actor, "actor.create")
        if any(cap not in self.CAPABILITIES for cap in capabilities):
            raise ValueError("unknown capability")
        if not secret:
            raise ValueError("secret must not be empty")
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            payload={"actor_id":actor_id,"role":role,"capabilities":sorted(set(capabilities))}
            replay=self._once(org,command_id,"actor.provisioned",payload)
            if replay[0]: self._conn.commit(); return
            if actor_id == actor:
                raise Unauthorized("an actor cannot provision itself")
            parents = {}
            for cap in capabilities:
                parent = self._conn.execute("SELECT id,task_id,expires_at FROM grants WHERE org_id=? AND actor_id=? AND capability=? AND revoked=0 AND delegable=1 AND (expires_at IS NULL OR expires_at>?) LIMIT 1",(org,actor,cap,int(time.time()))).fetchone()
                if parent is None:
                    raise Unauthorized(f"no delegable grant for {cap}")
                parents[cap] = parent
            self._conn.execute("INSERT INTO actors(org_id,id,role,secret_hash) VALUES (?,?,?,?)",
                               (org,actor_id,role,self._digest(secret)))
            for cap in capabilities:
                parent=parents[cap]
                self._conn.execute("INSERT INTO grants(id,org_id,actor_id,capability,task_id,parent_id,expires_at,delegable) VALUES (?,?,?,?,?,?,?,0)",
                                   (secrets.token_hex(16),org,actor_id,cap,parent["task_id"],parent["id"],parent["expires_at"]))
            self._finish(org,actor,command_id,"actor.provisioned",payload)
            self._conn.commit()
        except Exception:
            self._conn.rollback()
            raise

    def delegate(self, principal: Principal, target_id: str, capability: str,
                 command_id: str, *, task_id: str | None = None,
                 expires_at: int | None = None, parent_id: str | None = None) -> str:
        org, actor = self._identity(principal)
        self._require(org,actor,"authority.delegate")
        if capability not in self.CAPABILITIES: raise ValueError("unknown capability")
        if target_id == actor: raise Unauthorized("self-delegation is not allowed")
        if parent_id is None: raise Unauthorized("delegation requires a parent grant")
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            payload={"actor_id":target_id,"capability":capability,"task_id":task_id,"expires_at":expires_at,"parent_id":parent_id}
            replay=self._once(org,command_id,"authority.delegated",payload)
            if replay[0]: self._conn.commit(); return replay[1]
            parent = self._conn.execute("SELECT * FROM grants WHERE id=? AND org_id=? AND actor_id=? AND capability=? AND revoked=0 AND delegable=1",
                                        (parent_id,org,actor,capability)).fetchone() if parent_id else None
            if parent_id and parent is None: raise Unauthorized("delegation exceeds parent grant")
            if parent and parent["task_id"] is not None and task_id != parent["task_id"]:
                raise Unauthorized("delegated scope exceeds parent grant")
            if parent and parent["expires_at"] and (expires_at is None or expires_at>parent["expires_at"]):
                raise Unauthorized("delegated authority outlives parent grant")
            if self._conn.execute("SELECT 1 FROM actors WHERE org_id=? AND id=? AND active=1",(org,target_id)).fetchone() is None:
                raise NotFound("target actor not found")
            if task_id and self._conn.execute("SELECT 1 FROM tasks WHERE org_id=? AND id=?",(org,task_id)).fetchone() is None:
                raise NotFound("task not found")
            gid=secrets.token_hex(16)
            self._conn.execute("INSERT INTO grants(id,org_id,actor_id,capability,task_id,parent_id,expires_at) VALUES (?,?,?,?,?,?,?)",
                               (gid,org,target_id,capability,task_id,parent_id,expires_at))
            event_payload={"grant_id":gid,"actor_id":target_id,"capability":capability}
            self._finish(org,actor,command_id,"authority.delegated",event_payload,response=gid,request_payload=payload)
            self._conn.commit(); return gid
        except Exception:
            self._conn.rollback(); raise

    def revoke(self, principal: Principal, grant_id: str, command_id: str) -> None:
        org, actor = self._identity(principal); self._require(org,actor,"authority.revoke")
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            payload={"grant_id":grant_id}
            replay=self._once(org,command_id,"authority.revoked",payload)
            if replay[0]: self._conn.commit(); return
            self._conn.execute("UPDATE grants SET revoked=1 WHERE org_id=? AND id=?",(org,grant_id))
            self._conn.execute("WITH RECURSIVE descendants(id) AS (SELECT id FROM grants WHERE parent_id=? UNION ALL SELECT g.id FROM grants g JOIN descendants d ON g.parent_id=d.id) UPDATE grants SET revoked=1 WHERE id IN descendants",(grant_id,))
            self._finish(org,actor,command_id,"authority.revoked",payload)
            self._conn.commit()
        except Exception:
            self._conn.rollback(); raise

    def create_objective(self, principal: Principal, objective_id: str, title: str,
                         command_id: str) -> None:
        org, actor=self._identity(principal); self._require(org,actor,"objective.create")
        self._mutate(org,actor,command_id,"objective.created",{"objective_id":objective_id,"title":title},
                     lambda: self._conn.execute("INSERT INTO objectives(id,org_id,title) VALUES (?,?,?)",(objective_id,org,title)))

    def propose_task(self, principal: Principal, task_id: str, objective_id: str, title: str,
                     spec: str, command_id: str, dependencies: list[str] | None = None) -> None:
        org, actor=self._identity(principal); self._require(org,actor,"task.propose")
        deps=dependencies or []
        def change() -> None:
            if self._conn.execute("SELECT 1 FROM objectives WHERE id=? AND org_id=?",(objective_id,org)).fetchone() is None: raise NotFound("objective not found")
            self._conn.execute("INSERT INTO tasks(id,org_id,objective_id,title,spec,status,created_by) VALUES (?,?,?,?,?,'DRAFT',?)",(task_id,org,objective_id,title,spec,actor))
            for dep in deps:
                row=self._conn.execute("SELECT status FROM tasks WHERE id=? AND org_id=?",(dep,org)).fetchone()
                if row is None: raise NotFound(f"dependency not found: {dep}")
                self._conn.execute("INSERT INTO dependencies(task_id,depends_on) VALUES (?,?)",(task_id,dep))
        self._mutate(org,actor,command_id,"task.proposed",{"task_id":task_id,"dependencies":deps},change)

    def authorize_task(self, principal: Principal, task_id: str, executor_id: str,
                       command_id: str) -> None:
        org, actor=self._identity(principal); self._require(org,actor,"task.authorize",task_id)
        def change() -> None:
            task=self._task(org,task_id,"DRAFT")
            self._require(org,executor_id,"task.execute",task_id)
            self._conn.execute("UPDATE tasks SET status='AUTHORIZED',executor_id=?,version=version+1 WHERE id=? AND version=?",(executor_id,task_id,task["version"]))
        self._task_mutate(org,actor,command_id,task_id,"task.authorized",change)

    def start_task(self, principal: Principal, task_id: str, command_id: str) -> None:
        org,actor=self._identity(principal); self._require(org,actor,"task.execute",task_id)
        def change() -> None:
            task=self._task(org,task_id,"AUTHORIZED")
            if task["executor_id"] != actor: raise Unauthorized("task is assigned to another actor")
            rows=self._conn.execute("SELECT d.depends_on,t.status FROM dependencies d JOIN tasks t ON t.id=d.depends_on WHERE d.task_id=?",(task_id,)).fetchall()
            if any(row["status"]!="COMMITTED" for row in rows): raise InvalidTransition("dependencies are not committed")
            self._set_state(task,"EXECUTING")
        self._task_mutate(org,actor,command_id,task_id,"task.started",change)

    def submit_candidate(self, principal: Principal, task_id: str, content: str,
                         command_id: str) -> str:
        org,actor=self._identity(principal); self._require(org,actor,"task.submit",task_id)
        candidate_id=hashlib.sha256(content.encode()).hexdigest()
        def change() -> None:
            task=self._task(org,task_id,"EXECUTING")
            if task["executor_id"] != actor: raise Unauthorized("task is assigned to another actor")
            self._conn.execute("UPDATE tasks SET status='IMPLEMENTED',candidate_id=?,candidate=?,version=version+1 WHERE id=? AND version=?",(candidate_id,content,task_id,task["version"]))
        result=self._task_mutate(org,actor,command_id,task_id,"task.implemented",change,{"candidate_id":candidate_id})
        return result or candidate_id

    def begin_verification(self, principal: Principal, task_id: str, command_id: str) -> None:
        org,actor=self._identity(principal); self._require(org,actor,"task.verify",task_id)
        self._task_mutate(org,actor,command_id,task_id,"task.verifying",lambda: self._set_state(self._task(org,task_id,"IMPLEMENTED"),"VERIFYING"))

    def record_verification(self, principal: Principal, task_id: str, candidate_id: str,
                            environment_id: str, outcome: str, evidence: dict[str, Any],
                            command_id: str) -> str:
        org,actor=self._identity(principal); self._require(org,actor,"task.verify",task_id)
        if outcome not in {"PASS","FAIL_CANDIDATE","FAIL_INFRA","ABSTAIN"}: raise ValueError("invalid outcome")
        verification_id=secrets.token_hex(16)
        def change() -> None:
            task=self._task(org,task_id,"VERIFYING")
            if task["executor_id"]==actor: raise Unauthorized("execution role cannot verify its own work")
            if task["candidate_id"] != candidate_id: raise Conflict("verification candidate does not match current candidate")
            self._conn.execute("INSERT INTO verifications VALUES (?,?,?,?,?,?,?,?,?,?)",(verification_id,org,task_id,candidate_id,task["spec_version"],environment_id,outcome,json.dumps(evidence,sort_keys=True),actor,int(time.time())))
            state={"PASS":"VERIFIED","FAIL_CANDIDATE":"FAILED_CANDIDATE","FAIL_INFRA":"IMPLEMENTED","ABSTAIN":"ABSTAINED"}[outcome]
            self._conn.execute("UPDATE tasks SET status=?,verification_id=?,version=version+1 WHERE id=? AND version=?",(state,verification_id,task_id,task["version"]))
        def record() -> str:
            change()
            return verification_id
        result=self._task_mutate(org,actor,command_id,task_id,"verification.recorded",record,{"verification_id":verification_id,"candidate_id":candidate_id,"outcome":outcome})
        return result

    def commit_task(self, principal: Principal, task_id: str, command_id: str) -> None:
        org,actor=self._identity(principal); self._require(org,actor,"task.commit",task_id)
        def change() -> None:
            task=self._task(org,task_id,"VERIFIED")
            rec=self._conn.execute("SELECT * FROM verifications WHERE id=?",(task["verification_id"],)).fetchone()
            if rec is None or rec["outcome"]!="PASS" or rec["candidate_id"]!=task["candidate_id"] or rec["spec_version"]!=task["spec_version"]:
                raise InvalidTransition("valid candidate-bound verification required")
            self._set_state(task,"COMMITTED")
        self._task_mutate(org,actor,command_id,task_id,"task.committed",change)

    def retry_task(self, principal: Principal, task_id: str, command_id: str) -> None:
        org,actor=self._identity(principal); self._require(org,actor,"task.execute",task_id)
        def change() -> None:
            row=self._conn.execute("SELECT * FROM tasks WHERE org_id=? AND id=?",(org,task_id)).fetchone()
            if row is None: raise NotFound("task not found")
            if row["status"] not in {"FAILED_CANDIDATE","FAILED_INFRA","ABSTAINED"}:
                raise InvalidTransition(f"cannot retry from {row['status']}")
            if row["executor_id"] != actor: raise Unauthorized("task is assigned to another actor")
            self._conn.execute("UPDATE tasks SET status='EXECUTING',candidate_id=NULL,candidate=NULL,verification_id=NULL,version=version+1 WHERE id=? AND version=?",(task_id,row["version"]))
        self._task_mutate(org,actor,command_id,task_id,"task.retried",change)

    def cancel_task(self, principal: Principal, task_id: str, command_id: str) -> None:
        org,actor=self._identity(principal); self._require(org,actor,"task.cancel",task_id)
        def change() -> None:
            row=self._conn.execute("SELECT * FROM tasks WHERE org_id=? AND id=?",(org,task_id)).fetchone()
            if row is None: raise NotFound("task not found")
            if row["status"] in {"COMMITTED","CANCELLED"}:
                raise InvalidTransition(f"cannot cancel from {row['status']}")
            self._set_state(row,"CANCELLED")
        self._task_mutate(org,actor,command_id,task_id,"task.cancelled",change)

    def fail_infrastructure(self, principal: Principal, task_id: str, command_id: str) -> None:
        org,actor=self._identity(principal); self._require(org,actor,"task.execute",task_id)
        self._task_mutate(org,actor,command_id,task_id,"task.infrastructure_failed",lambda: self._set_state(self._task(org,task_id,"EXECUTING"),"FAILED_INFRA"))

    def task(self, principal: Principal, task_id: str) -> dict[str, Any]:
        org,_=self._identity(principal); row=self._conn.execute("SELECT * FROM tasks WHERE org_id=? AND id=?",(org,task_id)).fetchone()
        if row is None: raise NotFound("task not found")
        return dict(row)

    def events(self, principal: Principal) -> list[dict[str, Any]]:
        org,_=self._identity(principal)
        return [dict(row) for row in self._conn.execute("SELECT * FROM events WHERE org_id=? ORDER BY seq",(org,))]

    def reconcile(self, principal: Principal) -> dict[str, Any]:
        """Check durable state against event and verification invariants."""
        org,_=self._identity(principal)
        issues=[]
        event_rows=self._conn.execute("SELECT e.command_id,e.event_type,c.result FROM events e LEFT JOIN commands c ON c.org_id=e.org_id AND c.command_id=e.command_id WHERE e.org_id=? ORDER BY e.seq",(org,)).fetchall()
        if not event_rows: issues.append("organization has no bootstrap event")
        for row in event_rows:
            if row["result"] is None:
                issues.append(f"event {row['command_id']} has no command record")
                continue
            command=json.loads(row["result"])
            if command["event"] != row["event_type"]:
                issues.append(f"event type mismatch for command {row['command_id']}")
        command_count=self._conn.execute("SELECT count(*) AS n FROM commands WHERE org_id=?",(org,)).fetchone()["n"]
        if command_count!=len(event_rows): issues.append("command/event count mismatch")
        tasks=self._conn.execute("SELECT * FROM tasks WHERE org_id=? ORDER BY id",(org,)).fetchall()
        for task in tasks:
            if task["candidate"] is not None:
                digest=hashlib.sha256(task["candidate"].encode()).hexdigest()
                if digest!=task["candidate_id"]: issues.append(f"candidate digest mismatch for task {task['id']}")
            if task["status"] in {"IMPLEMENTED","VERIFYING","VERIFIED","COMMITTED"} and not task["candidate_id"]:
                issues.append(f"task {task['id']} has no candidate in {task['status']}")
            if task["status"] in {"VERIFIED","COMMITTED"}:
                record=self._conn.execute("SELECT * FROM verifications WHERE id=? AND org_id=?",(task["verification_id"],org)).fetchone()
                if record is None or record["outcome"]!="PASS" or record["task_id"]!=task["id"] or record["candidate_id"]!=task["candidate_id"] or record["spec_version"]!=task["spec_version"]:
                    issues.append(f"task {task['id']} has no matching passing verification")
        return {"ok":not issues,"issues":issues,"events":len(event_rows),"tasks":len(tasks)}

    def _identity(self, principal: Principal) -> tuple[str,str]:
        if not isinstance(principal,Principal) or principal._token not in self._sessions: raise Unauthorized("invalid or expired session")
        org,actor=self._sessions[principal._token].split("\0",1)
        row=self._conn.execute("SELECT active FROM actors WHERE org_id=? AND id=?",(org,actor)).fetchone()
        if row is None or not row["active"]: raise Unauthorized("actor is inactive")
        return org,actor

    def _require(self, org: str, actor: str, capability: str, task_id: str | None = None) -> None:
        now=int(time.time())
        row=self._conn.execute("SELECT 1 FROM grants g WHERE g.org_id=? AND g.actor_id=? AND g.capability=? AND g.revoked=0 AND (g.expires_at IS NULL OR g.expires_at>?) AND (g.parent_id IS NULL OR EXISTS(SELECT 1 FROM grants p WHERE p.id=g.parent_id AND p.revoked=0 AND (p.expires_at IS NULL OR p.expires_at>?))) AND (g.task_id IS NULL OR g.task_id=?) LIMIT 1",(org,actor,capability,now,now,task_id)).fetchone()
        if row is None: raise Unauthorized(f"missing capability: {capability}")

    def _once(self, org: str, command_id: str, event: str,
              payload: dict[str, Any]) -> tuple[bool, Any]:
        row=self._conn.execute("SELECT result FROM commands WHERE org_id=? AND command_id=?",(org,command_id)).fetchone()
        if row is None: return False, None
        stored=json.loads(row["result"])
        if stored["event"] != event or stored["payload"] != payload:
            raise Conflict("command_id was already used for a different command")
        return True, stored.get("response")

    def _finish(self, org: str, actor: str, command_id: str, event: str,
                payload: dict[str, Any], response: Any = None,
                request_payload: dict[str, Any] | None = None) -> None:
        now=int(time.time()); encoded=json.dumps(payload,sort_keys=True)
        self._conn.execute("INSERT INTO events(org_id,command_id,actor_id,event_type,payload,created_at) VALUES (?,?,?,?,?,?)",(org,command_id,actor,event,encoded,now))
        command_result=json.dumps({"event":event,"payload":request_payload if request_payload is not None else payload,"response":response},sort_keys=True)
        self._conn.execute("INSERT INTO commands(org_id,command_id,result) VALUES (?,?,?)",(org,command_id,command_result))

    def _mutate(self, org: str, actor: str, command_id: str, event: str,
                payload: dict[str, Any], change: Callable[[], Any]) -> None:
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            replay=self._once(org,command_id,event,payload)
            if replay[0]: self._conn.commit(); return replay[1]
            result=change()
            if isinstance(result,sqlite3.Cursor): result=None
            self._finish(org,actor,command_id,event,payload,response=result); self._conn.commit(); return result
        except Exception:
            self._conn.rollback(); raise

    def _task_mutate(self, org: str, actor: str, command_id: str, task_id: str,
                     event: str, change: Callable[[], Any], payload: dict[str, Any] | None = None) -> Any:
        data={"task_id":task_id,**(payload or {})}
        return self._mutate(org,actor,command_id,event,data,change)

    def _task(self, org: str, task_id: str, status: str) -> sqlite3.Row:
        row=self._conn.execute("SELECT * FROM tasks WHERE org_id=? AND id=?",(org,task_id)).fetchone()
        if row is None: raise NotFound("task not found")
        if row["status"]!=status: raise InvalidTransition(f"expected {status}, found {row['status']}")
        return row

    def _set_state(self, task: sqlite3.Row, state: str) -> None:
        if state not in self.STATES: raise ValueError("invalid state")
        cursor=self._conn.execute("UPDATE tasks SET status=?,version=version+1 WHERE id=? AND version=?",(state,task["id"],task["version"]))
        if cursor.rowcount!=1: raise Conflict("stale task version")
