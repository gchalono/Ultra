# Implementation progress register

| Item | Status | Evidence |
|---|---|---|
| Standalone repository and packaging | Implemented locally; remote bootstrap pending | `pyproject.toml`, this repository |
| Preserve three research phases and assignment | Implemented | `research/` |
| Research traceability and roadmap | Implemented as initial register | `docs/research-traceability.md`, `docs/roadmap.md` |
| Durable state and atomic events | Implemented | SQLite controller and tests |
| Idempotent command replay | Implemented for controller command responses | Matching command IDs replay stored results; divergent replays reject |
| Restart reconciliation | Implemented for ledger/event and verification invariants | `Controller.reconcile`; subprocess recovery demo |
| Capability grants and revocation | Partially implemented | Controller methods; tests for expiry and descendant revocation remain |
| Task state machine | Partially implemented | Happy path, dependencies, distinct candidate/infrastructure outcomes, retry and cancellation; failure injection remains |
| Independent mock verification | Implemented for local fixtures | Candidate/spec-bound verifier records |
| Policy interface | Implemented as proposal-only protocol | `src/ultra/policy.py` |
| End-to-end demo | Implemented | `python -m ultra.cli demo` |
| Adversarial/recovery tests | Partially implemented | 15 local tests cover capability, verifier, failure, retry, rollback, restart, and concurrent start paths; full process-kill matrix remains |
| Fusion source inspection | Partial read-only investigation | Read SQLite adapter, legacy DB boundary, and MIT license at pinned observed HEAD; no Fusion files copied or changed |
| Capability/state-machine reference code audit | Deferred | Controller authority implementation is original; production security and external isolation audit remain |
| Reference implementation source audit | Deferred | Full code-level license and behavior review is required before reuse |
| Independent acceptance handoff | Pending separate audit | No independent approval claimed |
