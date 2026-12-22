# Dependency-ordered roadmap

| Milestone | Scope | Dependencies | Exit evidence |
|---|---|---|---|
| M1 — Durable controller kernel (current) | Organization, identities, grants, objective/task rows, event log, lifecycle, mock verifier, policy boundary | None | Authority and lifecycle acceptance tests; restart demonstration |
| M2 — Resource coordination | Leases, fencing tokens, workspace ownership, scope admission/amendments, dependency-aware concurrency, semantic conflicts | M1 | Stale worker and conflict tests |
| M3 — Git execution and integration | Isolated worktrees, candidate commits, CAS ref updates, outbox, crash reconciliation | M2; transaction design | Crash-injection and concurrent integration tests |
| M4 — Production verification | Candidate isolation, confidential oracle boundary, property/differential/metamorphic checks, integrated-commit verification | M3 | Independent verifier threat model and leakage tests |
| M5 — Model-independent execution | Provider adapters, structured output, tool mediation, cancellation/retry, cost reservations | M1; M4 acceptance contract | Provider substitution and budget tests |
| M6 — Parallel engineering | Async execution, cohesion-aware decomposition, reassignment, selective coordination | M2, M3, M5 | Matched-resource parallelism pilot |
| M7 — Adversarial technical management | Independent proposals, objections tied to executable evidence, bounded resolution | M4, M6 | Compare proposer/challenger and single-manager conditions |
| M8 — Persistent executive leadership | Strategic planning, prioritization, resource allocation, longitudinal evaluation | M7 and evaluation telemetry | Multi-task longitudinal pilot |
| M9 — Institutional memory | Provenance-linked facts, intent dependencies, invalidation, procedural memory | M3, M4 | Stale-fact and boundary-repair tests |
| M10 — Adaptive organization | Dynamic role activation, model routing, policy experiments, resource-aware allocation | M5–M9 | Information-per-dollar comparisons |

Order is provisional. Do not start an inference-heavy experiment before deterministic fixtures and matched-resource baselines exist. Use integer monetary units for spend, separate reservations from provider-enforced limits, and treat semantic contradiction as a reasoning problem rather than a deterministic graph guarantee.
