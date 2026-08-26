# Slice 3 Development Baseline

This document records the review-only Slice 3 corpus evidence surface. It does
not claim Gate S3 passed, publication readiness, or MVP acceptance. The frozen
Corpus Snapshot and every downstream artifact remain inputs to human review;
relational data remains the source of truth and vector state remains disposable.

## Verified command surface

The focused Slice 3 checks are:

```sh
UV_CACHE_DIR=.local/uv-cache uv run --frozen python -m pytest \
  tests/domain/test_slice3_inventory.py \
  tests/domain/test_slice3_occurrences.py \
  tests/domain/test_slice3_discovery.py \
  tests/domain/test_slice3_question_occurrences.py \
  tests/domain/test_slice3_vector_projection.py \
  tests/domain/test_slice3_clustering.py \
  tests/domain/test_slice3_blueprint.py \
  tests/domain/test_slice3_reproducibility.py \
  tests/domain/test_slice3_review_import_domain.py \
  tests/integration/test_slice3_inventory_repository.py \
  tests/integration/test_slice3_inventory_cli.py \
  tests/integration/test_slice3_occurrence_repository.py \
  tests/integration/test_slice3_occurrences_cli.py \
  tests/integration/test_slice3_discovery_repository.py \
  tests/integration/test_slice3_discovery_cli.py \
  tests/integration/test_slice3_question_occurrences_repository.py \
  tests/integration/test_slice3_question_occurrences_cli.py \
  tests/integration/test_slice3_vector_projection_cli.py \
  tests/integration/test_slice3_clustering_repository.py \
  tests/integration/test_slice3_clustering_cli.py \
  tests/integration/test_slice3_blueprint_repository.py \
  tests/integration/test_slice3_blueprint_cli.py \
  tests/integration/test_slice3_review_import_repository.py \
  tests/integration/test_slice3_review_import_service.py \
  tests/contract/test_slice3_review_import_api.py \
  tests/integration/test_migrations.py \
  tests/uat/test_slice3_gate.py \
  tests/uat/test_slice3_review_api.py -q
```

The reproducibility UAT can be directed to a new ignored destination:

```sh
UV_CACHE_DIR=.local/uv-cache uv run --frozen python tools/run_slice3_uat.py \
  --source-root sample_data \
  --output-root .local/slice3/uat-review \
  --run-id slice3-uat
```

The UAT atomically stages inventory, occurrence candidates, broad discovery,
Question Occurrences, vector projection, clustering, and Blueprint artifacts.
It verifies every child artifact hash, rejects unexpected files and replay
conflicts, preserves diagnostic output when a stage fails, and returns nonzero
when review blockers prevent Gate acceptance. Its matrix explicitly checks
source verification, snapshot binding, unassigned denominator preservation,
raw-duplicate invariance, vector/canonical separation, scope isolation, the
80% planned-coverage threshold, and the separate zero publication-ready state.

The aggregate Gate command is:

```sh
UV_CACHE_DIR=.local/uv-cache uv run --frozen python tools/run_slice3_gate.py
```

Gate S3 locks the authoritative documents, Slice 3 modules, migrations,
tools, and targeted tests. It runs the aggregate check and targeted matrix,
then executes the same read-only UAT twice against one caller-provided output
root. Both diagnostic runs must reproduce every non-volatile child artifact;
the final acceptance check then propagates review blockers to the Gate manifest
and returns nonzero. A successful artifact build is not a Gate pass.
`--inject-failure` is available for the aggregate, targeted, UAT, and final
acceptance checks.

## Local human-review Web and audited import

The human-review Web is a local, draft-only operator surface. Start the audited
API on loopback with an explicit hash-verified UAT bundle, migrated relational
database, and reviewer allowlist:

```sh
UV_CACHE_DIR=.local/uv-cache uv run --frozen python tools/run_slice3_review_api.py \
  --review-bundle-root .local/gates/<gate-name>-uat-runs \
  --database-url sqlite:///.local/slice3-review.sqlite3 \
  --reviewer-user-id reviewer-1
```

In a second terminal, start the Web:

```sh
pnpm --dir apps/web dev
```

The Vite development server proxies `/api` to `127.0.0.1:8000`. The Web makes the four
review queues, their source-bound evidence, coverage blockers, saved-draft
state, and the single primary action—“validate, import, and rerun Gate S3”—
visible without duplicating actions. Export remains available as a recovery
path; submission is never automatic and a failed attempt does not clear the
local draft.

`POST /api/corpus-intelligence/review-imports` requires the exact draft schema,
`X-TOEFLex-Reviewer-User-Id`, `X-TOEFLex-Trace-Id`, and `Idempotency-Key`.
Before any decision write, the service:

1. revalidates the complete UAT root manifest, every child-stage manifest, and
   their immutable snapshot/run/version/status bindings;
2. requires the request reviewer, every draft reviewer, and the operator
   allowlist to agree;
3. matches every candidate and the complete displayed source evidence identity
   (path, package, digest, location, and evidence kind) to the active review
   bundle; and
4. validates the whole mixed batch before recording it in one transaction.

Occurrence, section, and cluster decisions are append-only. The frozen
Snapshot and machine `DiscoveryRun` remain unchanged; section decisions are a
separate audited overlay. The import record stores the payload digest and
ordered decision IDs, not the raw draft. Exact retries return replay counts;
changed content cannot reuse an idempotency key.

Only after the transaction commits does the fixed local runner invoke the full
Gate S3 command with the review database. The response distinguishes
`gate_passed`, `review_required`, and `gate_failed` and reports both the Gate
evidence root and the next review-bundle root. The new bundle becomes the
service's active review input only while review remains required, such as
cluster review after occurrence and section blockers have been resolved. A
passed or technically failed Gate does not replace the last reviewable bundle,
so an exact request retry remains replayable. This workflow never creates a
publication event.

The same review database can be supplied to a direct diagnostic Gate run:

```sh
UV_CACHE_DIR=.local/uv-cache uv run --frozen python tools/run_slice3_gate.py \
  --database-url sqlite:///.local/slice3-review.sqlite3
```

## Current real-corpus conclusion

The currently reviewed real inputs are bound to snapshot
`b56a4dbacd9774dd274000081246e1fb82920c181a013d8169b1a519457eab12`. The
expected unresolved evidence is 99 Exam Occurrence candidates and 27 Raw
Duplicate candidates, with 144 discovery results requiring section review: 270
human-review questions in the current first pass. There are no
accepted Question Cluster memberships or ranked clusters, all four planned
section coverages are 0%, and publication-ready coverage remains 0%. Therefore
the honest current conclusion is Gate S3 failure requiring human review; no
real Gate acceptance is claimed here.

## Boundaries

`sample_data/` is read-only. UAT and Gate output must be under an explicitly
ignored `.local/` destination (or a caller-provided temporary destination
outside the source root). No stage publishes content, accepts review
decisions, infers missing section assignments, or uses exam-probability
language. A failed or contaminated run is retained as diagnostic evidence but
cannot be mistaken for a complete artifact.
