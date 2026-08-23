---
status: accepted
---

# Use PostgreSQL-oriented relational persistence with disposable local projections

## Context

Canonical ownership, authorization, versioning, audit, and job state require relational transactions. Phase F must also run without a cloud account, container runtime, or locally installed PostgreSQL server.

## Decision

- Target PostgreSQL for the cloud relational source of truth and use SQLAlchemy plus Alembic for schema evolution.
- Use SQLite only as the disposable local and deterministic-test relational substitute.
- Prefer PostgreSQL relational vector capability when similarity work begins; expose vector access through a rebuildable projection port and use an in-memory projection in Phase F.
- Expose object storage behind a checksum-preserving port, with local filesystem storage as the Phase F substitute and an S3-compatible adapter deferred until a real cloud seam is exercised.
- Persist projection work through a transactional relational outbox.
- Keep durable leased-job state owned by Structuring Orchestration. Phase F uses an idempotent in-memory transport; selecting a hosted job transport is deferred until Slice 2 can exercise lease, heartbeat, retry, and workstation interruption behaviour.

## Consequences

No canonical or authorization fact may depend on object metadata, vector availability, or an in-memory queue. SQLite proves migration and adapter contracts locally but does not stand in for PostgreSQL concurrency, row isolation, or operational acceptance; those require a later PostgreSQL integration environment before production use.

