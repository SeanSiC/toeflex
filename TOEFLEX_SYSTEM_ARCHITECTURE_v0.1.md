# TOEFLex System Architecture v0.1

- **Status:** Accepted design baseline
- **Last updated:** 2026-08-24
- **Normative product source:** [TOEFLEX_PRODUCT_SPEC_v0.1.md](./TOEFLEX_PRODUCT_SPEC_v0.1.md)
- **Domain language:** [CONTEXT.md](./CONTEXT.md)

This document defines the initial system shape, module ownership, data placement, execution flow, and architectural invariants for TOEFLex. It deliberately leaves cloud vendors, model families, application frameworks, and detailed schemas to implementation planning and benchmark evidence.

## 1. Architectural drivers

The architecture must satisfy these product constraints:

- A multi-tenant platform with platform public and institution-private content.
- Full Reading, Listening, Speaking, and Writing learning loops.
- Approximately 65 GB of initial heterogeneous PDF, DOCX, audio, video, and archive material, including incomplete, repeated, conflicting, and degraded sources.
- Cloud-hosted product and agent control with heavy structuring models running on a small fleet of fixed workstations.
- Supported local profiles of Apple M1 Max with 32 GB unified memory and NVIDIA RTX 4060 Ti with 16 GB VRAM.
- Mandatory human publication review in MVP.
- Per-section corpus-derived publication-ready cumulative coverage of at least 80%.
- Reproducible provenance, versions, evaluations, and historical sessions.

## 2. System shape

MVP uses two deployment areas:

1. A **cloud control plane** implemented as a modular monolith with asynchronous job execution.
2. A **local processing plane** consisting of fixed, registered Processing Nodes that pull constrained structuring jobs.

The cloud control plane owns product state, authorization, publication, learning workflows, and job coordination. Processing Nodes execute resource-intensive local model work and return versioned artifacts; they do not own canonical product state.

```mermaid
flowchart TB
    subgraph Clients[Institution and platform clients]
        PA[Platform operations]
        IA[Institution administration and review]
        IN[Instructor experience]
        LE[Learner experience]
    end

    subgraph Cloud[Cloud control plane]
        ID[Identity and Institution Module]
        CL[Content Library Module]
        CI[Corpus Intelligence Module]
        SO[Structuring Orchestration Module]
        LC[Learning Content Module]
        PE[Practice and Evaluation Module]
        LM[Learner Model and Planning Module]
        AR[Constrained Agent Runtime]
    end

    subgraph Persistence[Persistence]
        PG[(Relational source of truth)]
        OS[(Object storage)]
        VI[(Derived vector index)]
        Q[(Durable job transport)]
    end

    subgraph Local[Fixed local processing plane]
        PN1[Apple Silicon Processing Node]
        PN2[NVIDIA Processing Node]
    end

    subgraph External[True external dependencies]
        CM[Cloud AI model provider]
    end

    PA --> ID
    PA --> SO
    IA --> ID
    IA --> CL
    IN --> LM
    LE --> PE
    LE --> LM
    ID --> PG
    CL --> PG
    CL --> OS
    CI --> PG
    CI --> VI
    SO --> PG
    SO --> Q
    LC --> PG
    PE --> PG
    PE --> OS
    LM --> PG
    AR --> CM
    AR --> CL
    AR --> LC
    AR --> LM
    PN1 --> Q
    PN2 --> Q
    PN1 --> OS
    PN2 --> OS
    PN1 --> SO
    PN2 --> SO
```

Arrows show allowed collaboration, not direct unrestricted database or network access. All calls cross the owning module's interface and carry actor and institution context where applicable.

## 3. Architectural principles

### 3.1 Modular monolith first

Cloud product modules run in one deployable application for MVP. Module ownership and interfaces are explicit, but internal calls remain in-process unless a real deployment seam requires transport. This concentrates business invariants without creating premature network failure modes.

Processing Nodes remain separately deployable because hardware, runtime, scheduling, and trust constraints genuinely differ from the cloud control plane.

### 3.2 Deep modules with small interfaces

Each module hides storage, workflow, validation, and versioning details behind a small business interface. Callers request outcomes such as publishing a reviewed content version or deriving a blueprint; they do not coordinate tables, model calls, or state transitions themselves.

The module interface is also its primary test surface. Internal model adapters, parsers, and storage adapters may vary without expanding the external interface.

### 3.3 Workflow before agent autonomy

Durable state machines control ingestion, structuring, review, publication, practice, and evaluation. Agents operate inside bounded workflow steps through typed tools. An agent cannot grant itself a tool, publish content, execute arbitrary SQL, or run arbitrary commands on a Processing Node.

### 3.4 Facts and derivations are distinct

Canonical records and immutable source references live in the relational source of truth. Large binary artifacts live in object storage. Embeddings and similarity indexes are rebuildable derivations, never the only copy of a business fact.

### 3.5 Uncertainty is data

The system records missing, ambiguous, conflicting, duplicated, degraded, and unsupported states. A model confidence score does not convert an uncertain value into an approved canonical fact.

## 4. Cloud modules and interfaces

Module names describe ownership, not independent microservices.

### 4.1 Identity and Institution Module

**Owns:** Users, Institutions, Memberships, role assignments, and authorization policy evaluation.

**Interface outcomes:**

- Establish or change institution membership.
- Authorize an actor for an action on a scoped resource.
- Resolve the institutions and roles through which a User may act.

All other modules pass explicit actor and institution context. They do not infer institution scope from a mutable client default.

### 4.2 Content Library Module

**Owns:** Source Packages, Source Assets, Source Evidence, Structured Drafts, Assessment Items, Stimuli, Response Specs, Scoring Specs, Content Versions, reviews, publication state, and content scope.

**Interface outcomes:**

- Submit and inventory a Source Package.
- Attach a schema-valid structuring result to an unpublished draft.
- Submit a canonical or derived version for review.
- Record a review decision.
- Publish, supersede, or withdraw a reviewed version.
- Retrieve an authorized, exact published version.

The module enforces publication authority, required evidence, blocking findings, immutable history, and public/private ownership rules.

### 4.3 Corpus Intelligence Module

**Owns:** Corpus Snapshots, Exam Occurrences, Raw Duplicate Groups, Question Occurrences, Question Clusters, Cluster Memberships, Coverage Policies, Corpus-Derived Blueprints, and Coverage Reports.

**Interface outcomes:**

- Freeze an identifiable corpus snapshot.
- Produce reviewed similarity-cluster candidates without losing original occurrences.
- Accept or revise primary cluster membership.
- Derive and report planned and publication-ready per-section scope for an explicit coverage policy.

The main interface is the derivation of a reproducible blueprint from a snapshot, clustering version, and policy. Similarity calculation and ranking mechanics remain implementation details.

### 4.4 Structuring Orchestration Module

**Owns:** Structuring jobs, job requirements, Processing Node capabilities, leases, attempts, progress, result manifests, retries, and terminal outcomes.

**Interface outcomes:**

- Request a discovery or publication structuring job.
- Lease compatible work to an authenticated Processing Node.
- Renew or expire a lease.
- Accept a schema-valid, idempotent result manifest.
- Expose observable progress and failure state.

This module does not interpret model output as canonical content. It hands validated draft artifacts to the Content Library or Corpus Intelligence module.

### 4.5 Learning Content Module

**Owns:** Explanations, Hint Sequences, Teaching Activities, their versions, generation evidence, review state, and publication state.

**Interface outcomes:**

- Record an agent-generated learning-content proposal for an exact Assessment Item version.
- Submit a proposal for review.
- Publish, supersede, or withdraw reviewed learning content under the correct content scope.
- Retrieve learning content authorized for a learner's Institution.

An Institution may add private learning content to a public Assessment Item without modifying the public item.

### 4.6 Practice and Evaluation Module

**Owns:** Delivered session instances, response capture, Attempts, deterministic evaluation, formative Evaluation versions, rubrics used, and response media.

**Interface outcomes:**

- Start a session from an accepted Learning Session Plan.
- Deliver exact, authorized content versions.
- Accept one immutable response submission.
- Evaluate an Attempt under an exact Scoring Spec.
- Re-evaluate by creating a new Evaluation version.

Speaking and Writing feedback remains formative. Official-score prediction is rejected at this interface for MVP.

### 4.7 Learner Model and Planning Module

**Owns:** Learner goals, Mastery Estimates, Review Plans, Learning Session Plans, and the evidence links used to derive them.

**Interface outcomes:**

- Apply a new Evaluation to derived learner state.
- Produce a Review Plan from Attempts, Evaluations, and Mastery Estimates.
- Produce the next Learning Session Plan under institution, instructor, and content constraints.

This module consumes immutable evaluation evidence; it does not modify Attempts or published content.

## 5. Agent runtime

The cloud Agent Runtime hosts two logical agent roles. These roles may share a framework or model provider; they remain separate in tools and product authority.

### 5.1 Content Enrichment Agent

May read an exact approved Assessment Item draft, its source evidence, and permitted reference material. It may propose:

- Explanations.
- Hint Sequences.
- Teaching Activities.
- Learning Objective assignments.

Its write capability ends at creating an unpublished proposal. It cannot alter canonical content, approve a review, or publish.

### 5.2 Learning Planning Agent

May read the learner's authorized history, current derived state, instructor constraints, and institution-visible published content. It may propose a Learning Session Plan through the Learner Model and Planning Module.

It cannot query another Institution, change an Evaluation, or update mastery directly.

### 5.3 Tool and execution rules

- Tools use versioned input and output schemas.
- Every tool call carries actor, institution, trace, and idempotency context.
- Tools return explicit not-found, unauthorized, conflict, unsupported, and review-required outcomes.
- Model, prompt, tool-schema, and input-content versions accompany every generated proposal or evaluation.
- Cloud model adapters are injected at a true external seam and can be replaced by test adapters.
- No agent receives arbitrary SQL, filesystem, network, shell, credential, publication, or role-management access.

## 6. Structuring workflow

### 6.1 Discovery pass

The discovery pass processes every eligible asset in a frozen Corpus Snapshot at sufficient fidelity to support scope selection:

1. Inventory assets and compute immutable identities.
2. Identify raw duplicate material.
3. Extract coarse document text, speech text, and media metadata.
4. Discover candidate sections, stimuli, item boundaries, and answer material.
5. Create Question Occurrences with preliminary Source Evidence.
6. Block blueprint acceptance when an occurrence cannot be assigned reliably to one examination section.
7. Generate similarity features and candidate Question Clusters using original content evidence, not item form or Learning Objective alone.
8. Route low-confidence or conflicting results for human resolution.
9. Derive frequency and planned per-section coverage after membership review.

Discovery results cannot be published to learners.

### 6.2 Publication pass

The publication pass deepens selected high-frequency content:

1. Parse native document structure where available.
2. Run OCR for page images and scans where required.
3. Run ASR and media segmentation where required.
4. Resolve layout, reading order, and stimulus-item relationships.
5. Associate answer keys or formative rubrics.
6. Capture exact page regions and media time ranges as Source Evidence.
7. Validate required fields and record quality findings.
8. Produce a schema-versioned Structured Draft and artifact manifest.
9. Generate enrichment proposals only after a usable item draft exists.
10. Require human review before publication.

A selected cluster contributes to publication-ready coverage only after its materially distinct original variants have reviewed, published canonical content and resolved membership evidence.

Each step is restartable. A retry uses stable package, asset, job, and artifact identities and cannot create a second canonical item silently.

## 7. Local Processing Nodes

### 7.1 Registration and capability

A Processing Node registers an authenticated identity and a versioned capability profile including:

- Operating system and architecture.
- Available accelerator and memory class.
- Supported task types.
- Installed model and runtime versions.
- Supported input and artifact schema versions.
- Current health and capacity.

The orchestration module leases work only when requirements and capability match.

### 7.2 Job contract

A leased job contains only the information required to execute the task:

- Job, attempt, trace, package, and institution-scope identifiers.
- Discovery or publication quality profile.
- Required capabilities and artifact schema version.
- Short-lived access to required input assets and output locations.
- Retention and cleanup instructions.
- Idempotency key and lease deadline.

A result contains:

- Result-manifest and schema versions.
- Artifact identities, hashes, and source-evidence mappings.
- Model and runtime versions.
- Quality findings and confidence values.
- Progress, timing, resource, and failure diagnostics.

### 7.3 Network and trust model

Processing Nodes initiate outbound communication and do not expose a general inbound control port. They pull leases, renew heartbeats, fetch task-scoped assets, upload artifacts, and submit result manifests using short-lived credentials.

The cloud Agent Runtime cannot run arbitrary commands on a Processing Node. Local execution is limited to registered task handlers selected by the job contract.

### 7.4 Runtime portability

Apple Silicon and NVIDIA implementations are adapters behind the same local task interface. They may use different acceleration runtimes or quantized models, but they must emit the same artifact schema and pass the same acceptance corpus.

Exact OCR, ASR, layout, embedding, and vision-language models are selected later through quality, memory, latency, and reproducibility benchmarks on both supported profiles.

### 7.5 Failure and cleanup

- Leases expire when heartbeat stops.
- Retriable work may be leased to another compatible node.
- Duplicate result submission is recognized by job attempt and idempotency identity.
- Partial artifacts are not accepted as a complete manifest.
- Temporary source and generated data are removed according to job retention instructions.
- Cleanup failure is observable and blocks the node from receiving sensitive work until resolved.

## 8. Persistence architecture

The hybrid persistence decision is recorded in [ADR-0001](./docs/adr/0001-hybrid-persistence.md).

### 8.1 Relational source of truth

The relational store holds transactional and versioned business facts:

- Institutions, Users, Memberships, and roles.
- Source-package and asset metadata.
- Structured drafts, content versions, reviews, and publication state.
- Source Evidence and quality findings.
- Corpus snapshots, occurrences, cluster memberships, policies, and reports.
- Agent-generation provenance.
- Learning plans, Attempts, Evaluations, Mastery Estimates, and Review Plans.
- Structuring jobs, leases, attempts, manifests, and audit history.

No caller uses a vector result as proof that a content record exists or is authorized.

### 8.2 Object storage

Object storage holds large immutable or versioned blobs:

- Raw source documents and archives.
- Page images and layout artifacts.
- Audio, video, segments, and transcripts.
- Learner response recordings.
- Large Structured Draft and diagnostic artifacts where appropriate.

Objects use immutable identities and checksums. Database records own their lifecycle and authorization; clients receive short-lived scoped access rather than general bucket access.

### 8.3 Vector index

The vector index is a rebuildable projection supporting:

- Candidate same-question clustering.
- Semantic content retrieval.
- Recommendation candidate recall.
- Within-scope similarity and deduplication support.

Every indexed record includes the canonical record version and effective content scope. Authorization filtering occurs before or inseparably with similarity search. Cross-institution private similarity is prohibited from institution-facing workflows.

MVP may use a relational vector extension. A separate vector store is introduced only when measured scale, latency, or operational requirements justify it.

### 8.4 Derived-index consistency

Canonical writes commit without depending on vector availability. An outbox or equivalent durable projection mechanism records index work. Stale, failed, or deleted projections are observable and repairable; all vector entries can be rebuilt from canonical records and authorized object artifacts.

## 9. Multi-tenant isolation

### 9.1 Scope model

Every private resource carries one owning Institution. Public content has platform scope. A promotion candidate references its private origin but becomes a distinct platform-owned version only after platform review.

### 9.2 Enforcement layers

- The Identity and Institution Module authorizes every scoped action.
- Relational access enforces institution predicates and database-level row isolation where supported.
- Object identities and short-lived access are institution-scoped.
- Vector queries require an effective content-scope filter.
- Job payloads include institution scope and task-minimal asset access.
- Logs and metrics avoid private source content and learner responses by default.

Application filtering alone is not an acceptable isolation control.

### 9.3 Institution-visible resolution

When a learner or instructor requests content, the authorized view may combine:

- Platform Public Content.
- The Institution's Private Content.
- Institution-private learning content attached to either public or private Assessment Items.

Private content from another Institution never participates in retrieval, counts, similarity candidates, or error detail.

## 10. Versioning and audit

The architecture treats the following as immutable or append-only after acceptance:

- Source Asset identity and raw content.
- Published Content Versions.
- Review and publication events.
- Submitted Attempts.
- Evaluation versions.
- Accepted Corpus Snapshots, clustering versions, and Coverage Reports.
- Completed job result manifests.

Mutable workflows advance by explicit state transition. Superseding, withdrawing, or re-evaluating creates new records and preserves historical references.

Every business-changing operation records actor, institution scope, time, trace, reason where applicable, and before/after version identity. Self-review records separate submission and approval events even when the actor is the same.

## 11. Observability and operations

Minimum operational signals include:

- Queue depth and job age by task class, without private content detail.
- Processing Node health, capability, lease, and cleanup status.
- Stage duration, retry count, failure class, and resource exhaustion.
- Artifact-schema, runtime, model, and prompt versions.
- Structuring quality findings and review turnaround.
- Vector projection lag and rebuild state.
- Tenant-isolation authorization denials.
- Practice delivery, media, deterministic evaluation, and formative-evaluation failures.
- Corpus coverage by section and clustering version.

Operational interfaces expose identifiers and classifications before raw content. Access to source or learner material requires an authorized diagnostic workflow and is audited.

## 12. Test strategy at module seams

- Test product behaviour through module interfaces rather than internal parser or storage state.
- Use in-memory or local test adapters for owned remote seams such as job transport and Processing Node communication.
- Use mock adapters for true external cloud model providers.
- Maintain contract tests for both Apple Silicon and NVIDIA Processing Node adapters.
- Maintain a frozen acceptance corpus covering native documents, scans, audio, video, duplicate inputs, missing material, conflicting answers, and degraded media.
- Assert observable artifacts, Source Evidence, state transitions, audit records, and idempotent outcomes.
- Run isolation tests using at least two Institutions across relational, object, vector, media, export, and error paths.

## 13. MVP deployment baseline

MVP consists of:

- One cloud application containing the cloud modules and constrained Agent Runtime.
- One relational source of truth.
- One object-storage system.
- Relational vector capability unless benchmarks require a separate index.
- One durable asynchronous job transport and workflow mechanism.
- A small registered pool containing at least one supported Apple Silicon node and one supported NVIDIA node for cross-profile acceptance.
- Web experiences for platform operations, institution content work, instructors, and learners; these may share one frontend deployment.

Scaling the cloud modules into separate deployables requires measured need and a new decision record because it creates new owned-remote seams and consistency costs.

## 14. Architectural acceptance

Architecture implementation is acceptable when it demonstrates the Product Spec Gates and, in addition:

- No business fact exists only in object metadata or the vector index.
- No agent or Processing Node can publish content or change authorization.
- Worker retries and duplicate submissions are idempotent.
- Both local runtime adapters satisfy the same task and artifact contracts.
- A vector index can be dropped and rebuilt without loss of canonical content or authorization state.
- An institution-private item cannot affect another Institution's retrieval or recommendation candidates.
- Historical sessions remain resolvable after content supersession and model upgrades.

## 15. Recorded decisions

- [ADR-0001: Use hybrid persistence with a relational source of truth](./docs/adr/0001-hybrid-persistence.md)
- [ADR-0002: Derive MVP scope from a frozen corpus snapshot](./docs/adr/0002-corpus-derived-blueprint.md)
- [ADR-0003: Use a cloud control plane with fixed local processing nodes](./docs/adr/0003-cloud-control-plane-local-workers.md)
- [ADR-0004: Use a Python cloud workspace and a React health shell](./docs/adr/0004-application-workspace.md)
- [ADR-0005: Use PostgreSQL-oriented relational persistence with disposable local projections](./docs/adr/0005-persistence-and-workflow.md)
- [ADR-0006: Keep identity and model providers behind typed application ports](./docs/adr/0006-identity-agents-and-configuration.md)
- [ADR-0007: Package Processing Nodes as a separate contract-driven Python distribution](./docs/adr/0007-processing-node-runtime.md)

## 16. Deferred architecture decisions

- Concrete cloud, identity, queue, workflow, database, and object-storage products.
- Agent framework and cloud model provider.
- Application language and web framework.
- Exact relational schema and transport protocols.
- Model selection and task-to-model routing for each hardware profile.
- Benchmark thresholds for latency, throughput, quality, and resource usage.
- Post-MVP review sampling and model rollout policy.

Deferred choices must preserve module ownership, content authority, data provenance, tenant isolation, rebuildable derivations, and the common Processing Node artifact contract.
