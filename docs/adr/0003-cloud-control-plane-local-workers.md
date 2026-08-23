---
status: accepted
---

# Use a cloud control plane with fixed local processing nodes

TOEFLex will keep multi-tenant product state, workflow control, constrained agents, review, publication, and learning in a cloud control plane while fixed registered workstations execute heavy structuring models. Processing Nodes pull typed, leased jobs over outbound connections and return versioned artifact manifests; Apple Silicon and NVIDIA implementations may differ internally but must satisfy the same task and artifact interfaces. This shape uses the available local accelerators without exposing local machines to arbitrary cloud-agent control or making learner and administrator devices part of the processing fleet.

## Consequences

The system must operate a durable job lifecycle with capability matching, heartbeats, lease expiry, retries, idempotent result acceptance, task-scoped credentials, and temporary-data cleanup. Local model and runtime adapters require cross-profile contract and acceptance-corpus tests. Workstation availability limits structuring throughput, while canonical product state remains recoverable in the cloud if a node fails.
