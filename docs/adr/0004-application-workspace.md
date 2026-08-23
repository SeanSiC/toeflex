---
status: accepted
---

# Use a Python cloud workspace and a React health shell

## Context

Phase F must establish one cloud-control-plane deployable containing the seven logical modules, one separate Processing Node deployable, and one web workspace without introducing later-Slice product behaviour. The same setup must be reproducible on macOS and Windows.

The Phase F host provided Python 3.14.6, `uv` 0.12.0, Node.js 22.23.1, and `pnpm` 11.19.0. Runnable package, API-health, type-check, test, and web-build checks are recorded in the development baseline.

## Decision

- Use Python 3.14, FastAPI, Pydantic, SQLAlchemy, and Alembic for the modular-monolith cloud application.
- Use a `uv` workspace and committed `uv.lock` for Python dependency locking.
- Use TypeScript, React, and Vite for the web workspace with a committed `pnpm-lock.yaml`.
- Limit Phase F web work to an accessible health shell. Future media delivery will use browser-native playback and recording APIs behind application services; no media SDK is adopted in Phase F.
- Keep each cloud logical module as an owned in-process boundary. Do not mirror the module diagram with network services.

## Consequences

Cloud and Processing Node code can share versioned contracts while remaining separate distributions. The web client consumes machine-readable contracts rather than Python implementation types. Python and JavaScript have separate locked dependency graphs, so the aggregate command must verify both.

