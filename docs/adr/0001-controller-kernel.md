# ADR 0001: deterministic local controller kernel

- Status: accepted provisionally
- Date: 2026-12-22

## Decision

Use Python 3.11+, standard-library SQLite in WAL mode, explicit state transitions, capability grants, and isolated controller methods as the initial kernel. Keep policies behind a proposal-only protocol. Use deterministic mock actors and verification; no paid inference or external infrastructure.

## Context

The supplied Phase III report recommends SQLite for the minimum viable controller, durable state and event writes in a transaction, explicit actor authority, and independent verification. Its own correction separates controller ledger commitment from Git integration, since Git and SQLite cannot share one atomic transaction.

## Consequences

The first slice is easy to run locally and has no runtime dependencies. State and audit events are atomic, but the event log is not sufficient to rebuild projections. In-process credentials and verification are not security isolation. Git integration, robust key derivation, schema upgrade migrations, command-result replay, and production process boundaries need later decisions.

## Revisit when

Multiple processes need concurrent workers; durable event replay becomes a requirement; a production authentication boundary is introduced; or Git effects enter the task lifecycle.
