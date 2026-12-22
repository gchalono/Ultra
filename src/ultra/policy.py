"""Small policy contract: policies propose commands; the controller validates them."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, Sequence


@dataclass(frozen=True)
class PolicyContext:
    event_type: str
    task_id: str | None
    objective_id: str | None


@dataclass(frozen=True)
class ProposedAction:
    command: str
    actor_id: str
    task_id: str | None = None
    rationale: str = ""


class OrganizationalPolicy(Protocol):
    """Read-only policy boundary. Returning an action grants no authority."""

    def on_event(self, context: PolicyContext) -> Sequence[ProposedAction]: ...


@dataclass(frozen=True)
class RoleConfiguration:
    """Persistent logical roles are independent of model runtime sessions."""

    name: str
    roles: tuple[str, ...]
    dormant_roles: tuple[str, ...] = ()


SINGLE_AGENT = RoleConfiguration("single-agent", ("implementer", "verifier"))
MANAGER_WORKER = RoleConfiguration("manager-worker", ("manager", "worker", "verifier"))
EXECUTIVE_DORMANT = RoleConfiguration(
    "executive-dormant",
    ("manager", "worker", "verifier", "co-ceo-a", "co-ceo-b", "technical-manager-a", "technical-manager-b"),
    ("co-ceo-a", "co-ceo-b", "technical-manager-a", "technical-manager-b"),
)
