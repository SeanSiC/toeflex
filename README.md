# TOEFLex

TOEFLex is a documentation-led proof of concept for governed, traceable TOEFL training content. The repository is currently limited to the Phase F engineering foundation; no learner or content-production feature is implemented yet.

## Phase F setup

Prerequisites:

- Python 3.14.6 managed by `uv` 0.12 or newer.
- Node.js 22 and `pnpm` 11.

From the repository root on macOS, Linux, or Windows PowerShell:

```sh
uv sync --all-packages --group dev --frozen
pnpm --dir apps/web install --frozen-lockfile
uv run python tools/dev.py check
uv run python tools/run_foundation_gate.py
```

The exact command surface and the evidence actually executed in Phase F are recorded in `docs/development/development-baseline.md`. Real source material under `sample_data/` is read-only and untracked.

