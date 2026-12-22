"""Deterministic valid and rejected workflow used by the CLI and acceptance tests."""

from __future__ import annotations

import tempfile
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

    recovered = Controller(database)
    manager_after_restart = recovered.authenticate("demo-org", "manager", "manager-secret")
    accepted_status = recovered.task(manager_after_restart, "accepted")["status"]
    rejected_status = recovered.task(manager_after_restart, "rejected")["status"]
    if accepted_status != "COMMITTED" or rejected_status != "FAILED_CANDIDATE":
        raise AssertionError(f"recovery mismatch: {accepted_status=} {rejected_status=}")
    recovered.close()
    return [f"accepted task after restart: {accepted_status}",
            f"rejected task after restart: {rejected_status}",
            f"durable events: {len(trace)}",
            "Git integration: not part of this demonstration"]


def demo_with_temporary_database() -> list[str]:
    with tempfile.TemporaryDirectory(prefix="ultra-demo-") as directory:
        return run_demo(Path(directory) / "ultra.sqlite3")
