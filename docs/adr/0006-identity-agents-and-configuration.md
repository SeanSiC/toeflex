---
status: accepted
---

# Keep identity and model providers behind typed application ports

## Context

The Product Spec fixes roles and publication authority but intentionally defers the identity provider, Agent framework, and cloud model provider. Phase F must not introduce an agent or a provider-specific domain contract.

## Decision

- Use an OpenID Connect authorization-code flow with PKCE at the external identity seam and a server-managed, secure, HTTP-only session at the web seam. Phase F provides no login flow; deterministic tests will use an injected identity adapter.
- Do not adopt an Agent framework in Phase F. Later agents will be application services constrained by versioned typed tool ports.
- Inject cloud-model providers behind a typed adapter. Provider SDK types, credentials, and responses must not enter domain or artifact contracts.
- Use typed environment configuration, ignored local `.env` files, and deployment-provided secrets. No secret value belongs in logs, fixtures, manifests, or repository files.
- Lock direct and transitive dependencies. Dependency updates must produce reviewed lockfile diffs and pass the aggregate Gate command.

## Consequences

Identity and model providers remain replaceable true external seams. The absence of an Agent framework is deliberate: Slice 5 must choose one only if a runnable typed-tool spike demonstrates value without widening authority.

