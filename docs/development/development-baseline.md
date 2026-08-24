# Phase F Development Baseline

This document records the command surface and technology evidence actually exercised for the TOEFLex Foundation Gate. It is not evidence for any later Slice or for production deployment; Gate S1 evidence is recorded separately in `docs/development/slice1-baseline.md`.

## Locked toolchain

The accepted Phase F host and lockfiles resolved the following versions:

| Area | Verified version |
| --- | --- |
| Host | macOS 26.5.2, Apple arm64 |
| Python | 3.14.6 |
| uv | 0.12.0 |
| FastAPI | 0.141.1 |
| Pydantic | 2.13.4 |
| SQLAlchemy | 2.0.52 |
| Alembic | 1.19.1 |
| Ruff | 0.16.4 |
| mypy | 1.20.2 |
| pytest | 8.4.2 |
| Node.js | 22.23.1 |
| pnpm | 11.19.0 |
| React | 19.2.7 |
| Vite | 8.1.0 |
| TypeScript | 6.0.3 |

Python versions and transitive dependencies are locked in `uv.lock`. Web dependencies are pinned in `apps/web/package.json` and locked in `apps/web/pnpm-lock.yaml`.

## Reproducible setup

The same repository-relative commands are used from macOS, Linux, and Windows PowerShell:

```sh
uv sync --all-packages --group dev --frozen
pnpm --dir apps/web install --frozen-lockfile
uv run python tools/dev.py check
uv run python tools/run_foundation_gate.py
```

The Phase F sandbox used `UV_CACHE_DIR=.local/uv-cache` to keep the package cache within the ignored repository-local runtime root. That environment variable is optional outside the managed sandbox.

## Verified commands

The following commands exited successfully on 2026-08-24:

```sh
git ls-remote --symref https://github.com/SeanSiC/toeflex.git HEAD
UV_CACHE_DIR=.local/uv-cache uv lock
UV_CACHE_DIR=.local/uv-cache uv sync --all-packages --group dev --frozen
pnpm --dir apps/web install --frozen-lockfile
pnpm --dir apps/web check
UV_CACHE_DIR=.local/uv-cache uv run --frozen python tools/validate_contracts.py
UV_CACHE_DIR=.local/uv-cache uv run --frozen python tools/migrations.py check
UV_CACHE_DIR=.local/uv-cache uv run --frozen python tools/sample_run.py
UV_CACHE_DIR=.local/uv-cache uv run --frozen python tools/preflight_real_sample.py --manifest .local/real-sample.json
UV_CACHE_DIR=.local/uv-cache uv run --frozen toeflex-cloud health
UV_CACHE_DIR=.local/uv-cache uv run --frozen toeflex-processing-node health
```

The web check was repeated after its first build to prove that generated `dist/` content does not contaminate later checks. The real-sample manifest is ignored; its single selected input was hashed and checked read-only without copying source bytes or creating tracked output.

The aggregate command subsequently passed with 49 Python tests and one web test. An injected `lint` constituent failure returned exit 97, and an injected Foundation Gate failure returned non-zero while atomically publishing a manifest with `status=failed` and `complete=false` under the ignored Gate-output root.

```sh
UV_CACHE_DIR=.local/uv-cache uv run --frozen python tools/dev.py check
UV_CACHE_DIR=.local/uv-cache uv run --frozen python tools/dev.py check --inject-failure lint
UV_CACHE_DIR=.local/uv-cache uv run --frozen python tools/run_foundation_gate.py --output .local/gates/foundation-injected-failure --inject-failure aggregate
```

The accepted Foundation Gate command and its final manifest are recorded after the last full run so their input digests bind this completed baseline.

## Foundation Gate acceptance evidence

After the repository-state documents were updated from the historical pre-implementation description, the complete Gate command passed again:

```sh
UV_CACHE_DIR=.local/uv-cache uv run --frozen python tools/run_foundation_gate.py --output .local/gates/foundation-acceptance-2 --real-sample-manifest .local/real-sample.json
```

The ignored manifest at `.local/gates/foundation-acceptance-2/run_manifest.json` records run `cc432856-ec9b-48d9-b8ec-1081ae1538e6` with `status=passed` and `complete=true`. Its five top-level checks are the aggregate command, cloud deployable health, Processing Node deployable health, atomic sample publication, and the selected real-sample preflight. All exited zero. The aggregate contained 49 passing Python tests and one passing web test.

Because this acceptance paragraph changes one digested input, the same Gate is run once more without further tracked-file edits; that latest ignored manifest is the handoff evidence for the exact final worktree.

## Runnable decision evidence

| Decision area | Executed evidence | Accepted limitation |
| --- | --- | --- |
| Cloud application | FastAPI health response exposes exactly seven in-process logical module boundaries. | No business endpoint or later-Slice workflow exists. |
| Web client | TypeScript typecheck, Vitest, ESLint, Prettier, and Vite production build pass. | Health shell only; browser media APIs are deferred until a media Slice. |
| Relational/migrations | Alembic applies, rolls back, and clean-rebuilds the Phase F schema in temporary SQLite databases. | PostgreSQL concurrency and row-isolation behaviour require a later integration environment. |
| Vector/object/job substitutes | Deterministic tests exercise rebuildable scoped vectors, checksum-preserving filesystem objects, idempotent jobs, and the relational outbox. | Hosted adapters are deferred until a true external seam is exercised. |
| Contracts | Five committed JSON Schemas and strict typed validators reject version mismatch, private-content-shaped diagnostics, partial completion, and unresolved evidence. | Model-specific payload types are intentionally excluded. |
| Processing Node | A separate distribution reports outbound-only capability and the shared contract version with no task handlers. | Apple/NVIDIA model runtimes remain deferred to their benchmark Slices. |
| Identity and agents | ADR-0006 accepts provider ports and deliberately adopts no Agent framework in Phase F. | Provider and framework selection require later typed-tool/runtime evidence. |
| Artifacts and observability | A deterministic synthetic run publishes the required bundle with hashes by atomic directory rename; rejection tests cover partial and conflicting runs. | Raw private content and learner responses are not accepted as diagnostics. |

## Deferred evidence, not Foundation blockers

- Windows execution of the cross-platform command surface remains to be repeated on the supported NVIDIA workstation before runtime-parity acceptance.
- PostgreSQL, S3-compatible object storage, a hosted durable job transport, OIDC provider, cloud-model provider, and model runtimes are not installed or claimed as verified Phase F products.
- `sample_data/` remains ignored and policy-read-only. Real-sample UAT output remains under ignored `.local/` paths.
