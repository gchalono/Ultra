# Controller architecture

## Trust and authority

The SQLite database is authoritative for organization, actor identity, grants, tasks, candidate records, verification records, and events. An adapter authenticates an actor using a secret and receives an opaque in-process session handle. Controller methods resolve the actor from that handle; callers do not select the acting identity in each command payload.

This boundary protects against accidental or agent-payload identity substitution inside the controller API. It does not protect the database, Python process, bootstrap secret, or verifier from a hostile process with local access. Real worker isolation and a trusted oracle are deferred.

Capabilities are explicit rows. Delegation requires both `authority.delegate` and a delegable parent grant matching the capability. Self-delegation is rejected, expiry cannot exceed the parent expiry, and revoking a parent recursively revokes descendants. Initial bootstrap is intentionally privileged.

## Transactions and authoritative state

SQLite WAL and `synchronous=FULL` are enabled. A controller command starts `BEGIN IMMEDIATE`, checks its command identifier, applies state changes, appends its event, records the command, and commits. Exceptions roll back the entire operation. SQLite permits only one simultaneous write transaction, and `BEGIN IMMEDIATE` can return `SQLITE_BUSY`; the connection's 15-second busy timeout is the current handling. See [SQLite transaction semantics](https://www.sqlite.org/lang_transaction.html).

The sequence number on `events` orders committed events. State rows are authoritative; the event table is an append-only audit trail, not a complete replay source. The project therefore does not claim event-sourced reconstruction.

Task updates use the observed row version in their SQL update. SQLite serializes writers, and a zero-row compare-and-swap raises a conflict. Dependency admission checks that all dependencies are committed before execution.

## Verification boundary

Only actors holding `task.verify` can begin and record verification. The current task executor cannot verify that task. A record is bound to the exact candidate SHA-256 digest, task, specification version, environment identifier, outcome, and evidence JSON. `PASS` is the only outcome that can reach `VERIFIED`; commit rechecks the stored record. A mock verifier still shares a process and does not provide confidential-oracle isolation.

## External effects

Ledger `COMMITTED` is a controller state only. It does not perform a Git ref update. Git's `update-ref <ref> <new> <old>` can reject a write unless the ref still matches the expected old object, but that compare-and-swap cannot atomically commit with SQLite. Git integration is deferred until a recoverable transaction/outbox and reconciliation design is specified. See [git-update-ref](https://git-scm.com/docs/git-update-ref).
