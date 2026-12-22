# Ultra

Ultra investigates persistent organizational structure for autonomous software engineering. Its first increment is a deterministic controller kernel, independent of model providers and role configuration.

## Current vertical slice

- SQLite in WAL mode is the authoritative state store. Each accepted command updates its state and appends an event in a single `BEGIN IMMEDIATE` transaction.
- Actor IDs are obtained from authenticated session handles. Capabilities come from expiring, revocable grants; delegated grants require a matching delegable parent.
- The task path is `DRAFT → AUTHORIZED → EXECUTING → IMPLEMENTED → VERIFYING → VERIFIED → COMMITTED`.
- Independent mock verification binds to the task, candidate digest, specification version, and environment. A failed candidate cannot be committed.
- A deterministic demo runs one accepted and one rejected workflow, closes the database, and checks recovery using a fresh controller instance.

This is an in-process authorization boundary, not process or operating-system isolation. Candidate execution, confidential test isolation, Git worktrees, Git/ledger crash reconciliation, production migrations, and provider integrations are not implemented.

## Setup

Requires Python 3.11 or newer. The package has no runtime dependencies.

```bash
python -m venv .venv
. .venv/bin/activate
python -m pip install -e .
python -m ultra.cli demo
python -m unittest discover -s tests -v
```

The package and tests use only Python's standard library.

## Source layout

- `src/ultra/controller.py`: schema, sessions, grants, event ledger, task lifecycle, verifier records.
- `src/ultra/policy.py`: non-mutating policy interface and configuration examples.
- `src/ultra/demo.py`: deterministic end-to-end demonstration.
- `docs/research-traceability.md`: research evidence, interpretations, implementation links, and revisit criteria.
- `docs/roadmap.md`: dependency-ordered milestones.
- `research/`: exact copies of the supplied source reports and assignment.

## Local limitations

Authentication stores SHA-256 digests as a minimal local fixture; production credential derivation and transport are not provided. Repeated `command_id` values replay the original response only when the command type and payload match; reusing an ID with a different payload is rejected. SQLite schema versioning currently detects unsupported versions; forward migrations remain future work. See the ADRs and progress register.
