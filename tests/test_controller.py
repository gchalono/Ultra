from __future__ import annotations

import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from ultra.controller import Conflict, Controller, InvalidTransition, Principal, Unauthorized
from ultra.demo import _actors


class ControllerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = Controller(f"{self.temp.name}/test.sqlite3")
        self.root, self.manager, self.worker, self.verifier = _actors(self.db)
        self.db.create_objective(self.manager, "o", "objective", "obj")

    def tearDown(self):
        self.db.close()
        self.temp.cleanup()

    def test_acceptance_and_restart_recovery(self):
        db, manager, worker, verifier = self.db, self.manager, self.worker, self.verifier
        path = db.database
        db.propose_task(manager, "t", "o", "task", "spec", "propose")
        db.authorize_task(manager, "t", "worker", "authorize")
        db.start_task(worker, "t", "start")
        with self.assertRaises(InvalidTransition):
            db.commit_task(manager, "t", "leadership-bypass")
        candidate = db.submit_candidate(worker, "t", "artifact", "submit")
        self.assertEqual(db.submit_candidate(worker, "t", "artifact", "submit"), candidate)
        db.begin_verification(verifier, "t", "begin")
        db.record_verification(verifier, "t", candidate, "mock", "PASS", {"ok": True}, "record")
        db.commit_task(manager, "t", "commit")
        db.close()
        fresh = Controller(path)
        manager = fresh.authenticate("demo-org", "manager", "manager-secret")
        self.assertEqual(fresh.task(manager, "t")["status"], "COMMITTED")
        self.assertEqual(fresh.events(manager)[-1]["event_type"], "task.committed")
        fresh.close()

    def test_failed_candidate_cannot_commit_and_worker_cannot_verify(self):
        db, manager, worker, verifier = self.db, self.manager, self.worker, self.verifier
        db.propose_task(manager, "t", "o", "task", "spec", "propose")
        db.authorize_task(manager, "t", "worker", "authorize")
        db.start_task(worker, "t", "start")
        candidate = db.submit_candidate(worker, "t", "artifact", "submit")
        with self.assertRaises(Unauthorized):
            db.begin_verification(worker, "t", "bad-verify")
        db.begin_verification(verifier, "t", "begin")
        db.record_verification(verifier, "t", candidate, "mock", "FAIL_CANDIDATE", {}, "record")
        with self.assertRaises(InvalidTransition):
            db.commit_task(manager, "t", "commit")
        self.assertEqual(db.task(manager, "t")["status"], "FAILED_CANDIDATE")
        db.retry_task(worker, "t", "retry")
        self.assertEqual(db.task(manager, "t")["status"], "EXECUTING")

    def test_wrong_candidate_and_skipped_transitions_are_rejected(self):
        db, manager, worker, verifier = self.db, self.manager, self.worker, self.verifier
        db.propose_task(manager, "t", "o", "task", "spec", "propose")
        with self.assertRaises(InvalidTransition):
            db.start_task(worker, "t", "skip")
        db.authorize_task(manager, "t", "worker", "authorize")
        db.start_task(worker, "t", "start")
        candidate = db.submit_candidate(worker, "t", "artifact", "submit")
        db.begin_verification(verifier, "t", "begin")
        with self.assertRaises(Conflict):
            db.record_verification(verifier, "t", "wrong-candidate", "mock", "PASS", {}, "wrong")
        self.assertEqual(db.task(manager, "t")["status"], "VERIFYING")
        self.assertNotEqual(candidate, "wrong-candidate")

    def test_capability_and_duplicate_command_rejection(self):
        db, manager, worker = self.db, self.manager, self.worker
        with self.assertRaises(Unauthorized):
            db.create_objective(worker, "x", "unauthorized", "untrusted")
        before = len(db.events(manager))
        db.create_objective(manager, "o2", "objective", "objective-2")
        after = len(db.events(manager))
        with self.assertRaises(Conflict):
            db.create_objective(manager, "o3", "duplicate command", "objective-2")
        self.assertEqual(len(db.events(manager)), after)
        self.assertEqual(after, before + 1)

    def test_policy_cannot_self_escalate(self):
        db, manager = self.db, self.manager
        with self.assertRaises(Unauthorized):
            db.provision_actor(manager, "manager", "manager", "new-secret", ["task.verify"], "self")
        with self.assertRaises(Unauthorized):
            db.delegate(manager, "manager", "task.verify", "self-delegate", parent_id="invalid")

    def test_parent_revocation_cascades_and_expiry_is_checked(self):
        db, root, manager = self.db, self.root, self.manager
        parent = db._conn.execute(
            "SELECT id FROM grants WHERE org_id='demo-org' AND actor_id='root' AND capability='task.execute' AND delegable=1 LIMIT 1"
        ).fetchone()["id"]
        expired_id = db.delegate(root, "manager", "task.execute", "expired", parent_id=parent,
                                 expires_at=int(time.time()) - 2)
        with self.assertRaises(Unauthorized):
            db._require("demo-org", "manager", "task.execute")
        live_id = db.delegate(root, "manager", "task.execute", "live", parent_id=parent)
        db._require("demo-org", "manager", "task.execute")
        db.revoke(root, parent, "revoke-parent")
        with self.assertRaises(Unauthorized):
            db._require("demo-org", "manager", "task.execute")
        self.assertTrue(db._conn.execute("SELECT revoked FROM grants WHERE id=?", (live_id,)).fetchone()["revoked"])
        self.assertTrue(db._conn.execute("SELECT revoked FROM grants WHERE id=?", (expired_id,)).fetchone()["revoked"])

    def test_cancellation_is_terminal(self):
        db, manager = self.db, self.manager
        db.propose_task(manager, "t", "o", "task", "spec", "propose")
        db.cancel_task(self.root, "t", "cancel")
        self.assertEqual(db.task(manager, "t")["status"], "CANCELLED")
        with self.assertRaises(InvalidTransition):
            db.cancel_task(self.root, "t", "cancel-again")

    def test_persistent_executive_identity_is_dormant(self):
        executive = self.db.authenticate("demo-org", "co-ceo-a", "co-ceo-a-secret")
        with self.assertRaises(Unauthorized):
            self.db.create_objective(executive, "exec-objective", "not authorized", "exec-command")
        role = self.db._conn.execute(
            "SELECT role,active FROM actors WHERE org_id='demo-org' AND id='co-ceo-a'"
        ).fetchone()
        self.assertEqual((role["role"], role["active"]), ("co-ceo-a", 1))

    def test_forged_session_is_rejected(self):
        with self.assertRaises(Unauthorized):
            self.db.create_objective(Principal("pretend-manager"), "fake", "forged", "fake-command")

    def test_worker_cannot_authorize_own_task_or_verify_own_candidate(self):
        db, manager, worker, root = self.db, self.manager, self.worker, self.root
        db.propose_task(manager, "t", "o", "task", "spec", "propose")
        with self.assertRaises(Unauthorized):
            db.authorize_task(worker, "t", "worker", "worker-authorize")
        db.authorize_task(manager, "t", "worker", "manager-authorize")
        db.start_task(worker, "t", "start")
        candidate = db.submit_candidate(worker, "t", "artifact", "submit")
        parent = db._conn.execute(
            "SELECT id FROM grants WHERE org_id='demo-org' AND actor_id='root' AND capability='task.verify' AND delegable=1 LIMIT 1"
        ).fetchone()["id"]
        db.delegate(root, "worker", "task.verify", "deliberately-bad-config", parent_id=parent)
        db.begin_verification(worker, "t", "worker-begins-verification")
        with self.assertRaises(Unauthorized):
            db.record_verification(worker, "t", candidate, "mock", "PASS", {}, "worker-verifies-self")
        self.assertEqual(db.task(manager, "t")["status"], "VERIFYING")

    def test_infrastructure_failure_can_retry_without_marking_candidate_bad(self):
        db, manager, worker, verifier = self.db, self.manager, self.worker, self.verifier
        db.propose_task(manager, "t", "o", "task", "spec", "propose")
        db.authorize_task(manager, "t", "worker", "authorize")
        db.start_task(worker, "t", "start")
        db.fail_infrastructure(worker, "t", "infra-failure")
        self.assertEqual(db.task(manager, "t")["status"], "FAILED_INFRA")
        db.retry_task(worker, "t", "retry")
        candidate = db.submit_candidate(worker, "t", "artifact", "submit")
        db.begin_verification(verifier, "t", "begin")
        db.record_verification(verifier, "t", candidate, "mock", "FAIL_INFRA", {"runner": "offline"}, "infra-verification")
        self.assertEqual(db.task(manager, "t")["status"], "IMPLEMENTED")
        db.begin_verification(verifier, "t", "begin-again")
        db.record_verification(verifier, "t", candidate, "mock-recovered", "PASS", {"ok": True}, "pass-after-infra")
        db.commit_task(manager, "t", "commit")
        self.assertEqual(db.task(manager, "t")["status"], "COMMITTED")

    def test_verifier_abstention_blocks_commit_until_worker_retries(self):
        db, manager, worker, verifier = self.db, self.manager, self.worker, self.verifier
        db.propose_task(manager, "t", "o", "task", "spec", "propose")
        db.authorize_task(manager, "t", "worker", "authorize")
        db.start_task(worker, "t", "start")
        candidate = db.submit_candidate(worker, "t", "artifact", "submit")
        db.begin_verification(verifier, "t", "begin")
        db.record_verification(verifier, "t", candidate, "mock", "ABSTAIN", {}, "abstain")
        with self.assertRaises(InvalidTransition):
            db.commit_task(manager, "t", "commit")
        db.retry_task(worker, "t", "retry")
        self.assertEqual(db.task(manager, "t")["status"], "EXECUTING")

    def test_event_failure_rolls_back_state_mutation(self):
        db, manager = self.db, self.manager
        original_finish = db._finish
        def insert_then_fail(*args, **kwargs):
            original_finish(*args, **kwargs)
            raise RuntimeError("simulated event write failure")
        before = len(db.events(manager))
        with patch.object(db, "_finish", side_effect=insert_then_fail):
            with self.assertRaises(RuntimeError):
                db.create_objective(manager, "rolled-back", "must not persist", "event-failure")
        self.assertEqual(len(db.events(manager)), before)
        self.assertIsNone(db._conn.execute("SELECT 1 FROM objectives WHERE id='rolled-back'").fetchone())

    def test_concurrent_start_has_single_winner(self):
        db, manager, worker = self.db, self.manager, self.worker
        db.propose_task(manager, "t", "o", "task", "spec", "propose")
        db.authorize_task(manager, "t", "worker", "authorize")
        path=db.database
        def start(command_id):
            separate=Controller(path)
            principal=separate.authenticate("demo-org","worker","worker-secret")
            try:
                separate.start_task(principal,"t",command_id)
                return "started"
            except InvalidTransition:
                return "rejected"
            finally:
                separate.close()
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(start,["concurrent-a","concurrent-b"]))
        self.assertCountEqual(results,["started","rejected"])
        starts=[event for event in db.events(manager) if event["event_type"]=="task.started"]
        self.assertEqual(len(starts),1)

    def test_dependency_must_be_committed(self):
        db, manager, worker = self.db, self.manager, self.worker
        db.propose_task(manager, "upstream", "o", "upstream", "spec", "p1")
        db.propose_task(manager, "downstream", "o", "downstream", "spec", "p2", ["upstream"])
        db.authorize_task(manager, "downstream", "worker", "a2")
        with self.assertRaises(InvalidTransition):
            db.start_task(worker, "downstream", "s2")


if __name__ == "__main__":
    unittest.main()
