# Repository Baseline

This record captures the Phase F repository provenance established before any staging or implementation history was created.

## Observed state

- Observation date: 2026-08-24.
- Local root: `/Users/seansic/projects/toeflex`.
- Declared remote: `https://github.com/SeanSiC/toeflex.git`.
- The local root was not a Git working tree before Phase F.
- `git ls-remote --symref https://github.com/SeanSiC/toeflex.git HEAD` exited successfully and returned no refs.
- GitHub reported the remote repository as empty with `main` as its declared default branch and no existing pull request.
- `sample_data/` was approximately 64 GB with 523 files and contained at least one `.DS_Store` file.
- `sample_data/` was inspected only through read-only inventory commands and remains unmodified.
- After the empty-remote check, `git init -b main` initialized only the exact TOEFLex root and the declared URL was attached as `origin`.
- `git status --short --branch --ignored` showed `.DS_Store` and `sample_data/` as ignored rather than tracking candidates.

## Accepted design-document inventory

The following pre-existing design documents are intended for tracking:

- `AGENTS.md`
- `CONTEXT.md`
- `TOEFLEX_PRODUCT_SPEC_v0.1.md`
- `TOEFLEX_SYSTEM_ARCHITECTURE_v0.1.md`
- `TOEFLEX_IMPLEMENTATION_PLAN_v0.1.md`
- `docs/adr/0001-hybrid-persistence.md`
- `docs/adr/0002-corpus-derived-blueprint.md`
- `docs/adr/0003-cloud-control-plane-local-workers.md`

## Commands used

```sh
git ls-remote --symref https://github.com/SeanSiC/toeflex.git HEAD
git init -b main
git remote add origin https://github.com/SeanSiC/toeflex.git
git status --short --branch --ignored
du -sh sample_data
find sample_data -name .DS_Store -print
find sample_data -type f | wc -l
```

The ignore policy was created before any staging. It excludes authorized real source material, operating-system metadata, secrets, caches, local databases, downloaded models, logs, transcripts, learner recordings, and generated run output.
