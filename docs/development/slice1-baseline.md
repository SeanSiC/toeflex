# Slice 1 Development Baseline

This document records the controlled institution-private Reading loop exercised for Gate S1. It is evidence for Slice 1 only; it does not claim real source processing, four-skill completion, production deployment, or MVP acceptance.

## Verified command surface

Slice 1 extends the Foundation command surface with one aggregate Gate command:

```sh
UV_CACHE_DIR=.local/uv-cache uv run --frozen python tools/run_slice1_gate.py
```

The Gate runs the full workspace check, the targeted Slice 1 test matrix, and the same controlled UAT request twice against one relational database and one atomic artifact root. Its manifest binds the authoritative documents, accepted ADRs, lockfiles, migrations, Gate/UAT tooling, tests, and every Python file in the four Slice 1 modules.

## Accepted Slice 1 behavior

The controlled path proves:

- Explicit actor and Institution context at private module interfaces, including stable non-disclosing cross-Institution outcomes and Institution-scoped relational foreign keys enforced by SQLite.
- An initial controlled-input `accept` audit event committed atomically with the Source Package, Structured Draft, Assessment Item, and Content Version.
- Separate submit and approve audit actions when one User holds both editor and reviewer roles.
- An institution-private Content Version lifecycle with exact Source Evidence and blocking-finding publication gates.
- An immutable published Content Version snapshot; supersession and withdrawal advance a separate lifecycle projection and append an event without rewriting the published row.
- Exact published-version delivery, one immutable Attempt, deterministic Evaluation, and historical replay after terminal content state.
- A controlled Assessment Item bound to exactly one Learning Objective for Slice 1, with a deterministic Mastery Estimate, Review Plan, and next Learning Session Plan derived from exact Attempt and Evaluation versions.
- Durable actor, Institution, time, trace, idempotency, and exact-version audit metadata for session, Attempt, Evaluation, and learner-state writes.
- Atomic, self-describing UAT artifacts whose exact rerun produces no duplicate canonical records or audit operations.

## Persistence and artifact evidence

The relational source of truth is extended by migrations `20260824_0002` through `20260824_0004`. Every tenant-owned cross-table reference includes Institution scope, and the SQLite substitute enables foreign-key enforcement on migration and runtime connections. Published canonical content remains frozen after publication, while a separately constrained lifecycle head provides the current learner-visible state. Attempts and Evaluation versions are append-only; one Evaluation application creates one atomic learner-state aggregate.

The synthetic UAT bundle contains submitted source/draft snapshots, lifecycle events, published content, initial and next plans, delivered session, Attempt, Evaluation, Mastery Estimate, Review Plan, row-count metrics, audit events, quality/error output, input/run/artifact manifests, and per-file hashes. It remains under ignored `.local/` paths and does not read or mutate `sample_data/`.

## Gate acceptance evidence

The final Gate S1 handoff manifest is published only after the complete tracked worktree passes formatting, linting, strict type analysis, contract validation, migration upgrade/downgrade/rebuild, deterministic tests, web checks, the targeted Slice 1 matrix, and the identical double-UAT check. The ignored final manifest path and exact UAT digest are reported with the implementation handoff; changing this tracked document requires the Gate to run again because it is a digested input.

## Deferred work

Gate S1 does not implement multi-objective Assessment Items, OCR, ASR, Processing Node task execution, real-source structuring, vector retrieval, public promotion, agents, complete web experiences, or Reading/Listening/Speaking/Writing MVP coverage. Those remain dependent later Slices and require separate authorization.
