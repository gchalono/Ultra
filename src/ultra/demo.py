"""Deterministic valid and rejected workflow used by the CLI and acceptance tests."""

from __future__ import annotations

import tempfile
import json
import os
import subprocess
import sys
from pathlib import Path

from .controller import Controller, InvalidTransition, Principal


def _actors(controller: Controller) -> tuple[Principal, Principal, Principal, Principal]:
    root = controller.bootstrap("demo-org", "Ultra demo", "root", "bootstrap", "root-secret")
    controller.provision_actor(root, "manager", "manager", "manager-secret",
                               ["objective.create", "task.propose", "task.authorize", "task.commit"], "actor-manager")
    controller.provision_actor(root, "worker", "worker", "worker-secret",
                               ["task.execute", "task.submit"], "actor-worker")
    controller.provision_actor(root, "verifier", "verifier", "verifier-secret",
                               ["task.verify"], "actor-verifier")
    for role in ("co-ceo-a", "co-ceo-b", "technical-manager-a", "technical-manager-b"):
        controller.provision_actor(root, role, role, f"{role}-secret", [], f"actor-{role}")
    return (root, controller.authenticate("demo-org", "manager", "manager-secret"),
            controller.authenticate("demo-org", "worker", "worker-secret"),
            controller.authenticate("demo-org", "verifier", "verifier-secret"))


def run_demo(database: str | Path) -> list[str]:
    controller = Controller(database)
    _, manager, worker, verifier = _actors(controller)
    controller.create_objective(manager, "objective-1", "Prove the controller lifecycle", "objective")
    controller.propose_task(manager, "accepted", "objective-1", "Accepted candidate", "artifact must be accepted", "propose-accepted")
    controller.authorize_task(manager, "accepted", "worker", "authorize-accepted")
    controller.start_task(worker, "accepted", "start-accepted")
    accepted_id = controller.submit_candidate(worker, "accepted", "deterministic: correct artifact", "submit-accepted")
    controller.begin_verification(verifier, "accepted", "verify-start-accepted")
    controller.record_verification(verifier, "accepted", accepted_id, "mock-v1", "PASS",
                                   {"checks": ["candidate identity", "fixture acceptance"]}, "verify-accepted")
    controller.commit_task(manager, "accepted", "commit-accepted")

    controller.propose_task(manager, "rejected", "objective-1", "Rejected candidate", "artifact must fail", "propose-rejected")
    controller.authorize_task(manager, "rejected", "worker", "authorize-rejected")
    controller.start_task(worker, "rejected", "start-rejected")
    rejected_id = controller.submit_candidate(worker, "rejected", "deterministic: incorrect artifact", "submit-rejected")
    controller.begin_verification(verifier, "rejected", "verify-start-rejected")
    controller.record_verification(verifier, "rejected", rejected_id, "mock-v1", "FAIL_CANDIDATE",
                                   {"checks": ["fixture rejection"]}, "verify-rejected")
    try:
        controller.commit_task(manager, "rejected", "commit-rejected")
    except InvalidTransition:
        pass
    else:
        raise AssertionError("a failed candidate was committed")
    trace = controller.events(manager)
    controller.close()

    recovery_script = """
import json, sys
from ultra.controller import Controller
db = Controller(sys.argv[1])
manager = db.authenticate('demo-org', 'manager', 'manager-secret')
result = {'accepted_status': db.task(manager, 'accepted')['status'],
          'rejected_status': db.task(manager, 'rejected')['status'],
          'reconciliation': db.reconcile(manager)}
db.close()
print(json.dumps(result, sort_keys=True))
"""
    env=os.environ.copy()
    src_path=str(Path(__file__).resolve().parents[1])
    env["PYTHONPATH"]=src_path+(os.pathsep+env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    recovered=subprocess.run([sys.executable,"-c",recovery_script,str(database)],env=env,
                             check=True,capture_output=True,text=True)
    result=json.loads(recovered.stdout)
    accepted_status=result["accepted_status"]
    rejected_status=result["rejected_status"]
    if accepted_status != "COMMITTED" or rejected_status != "FAILED_CANDIDATE" or not result["reconciliation"]["ok"]:
        raise AssertionError(f"recovery mismatch: {result}")
    lines=[f"accepted task after fresh process: {accepted_status}",
           f"rejected task after fresh process: {rejected_status}",
           f"ledger reconciliation: {result['reconciliation']}",
           "Git integration: not part of this demonstration"]
    lines.extend(f"event {event['seq']:02d} {event['event_type']} actor={event['actor_id']}"
                 for event in trace)
    return lines


def demo_with_temporary_database() -> list[str]:
    with tempfile.TemporaryDirectory(prefix="ultra-demo-") as directory:
        return run_demo(Path(directory) / "ultra.sqlite3")
