# TOEFLex Implementation Plan v0.1

- **Status:** Foundation Gate, Slice 1 Gate, and Slice 2 Gate verified; Slice 3 and later work have not started
- **Last updated:** 2026-08-24
- **Requirements source of truth:** [TOEFLEX_PRODUCT_SPEC_v0.1.md](./TOEFLEX_PRODUCT_SPEC_v0.1.md)
- **Architecture baseline:** [TOEFLEX_SYSTEM_ARCHITECTURE_v0.1.md](./TOEFLEX_SYSTEM_ARCHITECTURE_v0.1.md)
- **Domain language:** [CONTEXT.md](./CONTEXT.md)
- **Decision records:** [ADR-0001](./docs/adr/0001-hybrid-persistence.md), [ADR-0002](./docs/adr/0002-corpus-derived-blueprint.md), [ADR-0003](./docs/adr/0003-cloud-control-plane-local-workers.md), [ADR-0004](./docs/adr/0004-application-workspace.md), [ADR-0005](./docs/adr/0005-persistence-and-workflow.md), [ADR-0006](./docs/adr/0006-identity-agents-and-configuration.md), [ADR-0007](./docs/adr/0007-processing-node-runtime.md)

This Plan controls implementation order, dependencies, deliverables, verification, Gates, and stop conditions. It does not change product scope. If this Plan conflicts with the Product Spec, architecture baseline, domain language, or an accepted ADR, the Plan must be corrected before implementation continues.

## 1. Authorization and execution rules

Creating this Plan does not authorize implementation, dependency installation, model download, cloud-resource creation, Git initialization, commit, push, pull request, deployment, publication, or any other remote write.

When implementation is separately authorized:

- Execute one Phase or Slice at a time and stop at its Gate.
- Do not begin a dependent Slice while its prerequisite Gate is open or failed.
- Stage explicit paths only; never use `git add -A` around the 65 GB sample corpus.
- Treat `sample_data/` as read-only input and keep real-sample outputs outside tracked source paths.
- Preserve raw source values and model outputs separately from reviewed canonical values.
- Test through module interfaces and observable artifacts rather than internal implementation state.
- Do not add a network seam merely to mirror the module diagram; the cloud control plane remains a modular monolith for MVP.
- Do not widen a Slice to adjacent features because an internal abstraction appears reusable.
- Record every accepted deviation from this Plan and confirm it remains within the Product Spec.

## 2. Observed repository baseline

As verified on 2026-08-24:

- The local directory contains the accepted design documents and approximately 65 GB under `sample_data/`.
- The local directory is not currently a Git working tree.
- The declared remote is `https://github.com/SeanSiC/toeflex.git`.
- A read-only `git ls-remote --symref ... HEAD` completed successfully and advertised no refs, consistent with an empty remote at that moment.
- No application package manifest, source tree, migration, test suite, verified development command, or CI workflow exists yet.
- `.DS_Store` files exist locally and must not enter tracked fixtures, manifests, counts, or hashes.

Remote and local facts are time-sensitive. Phase F must recheck them before making repository changes.

## 3. Delivery strategy

Implementation proceeds through narrow vertical slices. The first business slice proves a controlled institution-private Reading loop without cloud models or local structuring models. Later slices replace controlled inputs with real structuring, add corpus-derived scope, complete all four sections, introduce constrained agents, expose web experiences, and finally process selected clusters to 80% publication-ready coverage.

```text
Phase F  Engineering and decision baseline
   |
   v
Slice 1  Controlled private Reading business loop
   |
   v
Slice 2  Processing Node contract and real Reading structuring
   |
   v
Slice 3  Corpus discovery, same-question clustering, and planned scope
   |
   v
Slice 4  Representative four-skill publication and evaluation
   |
   v
Slice 5  Constrained content-enrichment agent
   |
   v
Slice 6  Learner model, review planning, and constrained session planning
   |
   v
Slice 7  Multi-role web experiences and public/private governance
   |
   v
Slice 8  Per-section 80% publication-ready coverage and runtime parity
   |
   v
Phase 9  Operational hardening and final MVP UAT
```

No date estimate is assigned before Phase F records the toolchain, model benchmark cost, workstation availability, corpus inventory, and human-review capacity.

## 4. Plan-wide deliverable conventions

### 4.1 Logical module ownership

The implementation must preserve the seven cloud modules defined by the architecture:

- Identity and Institution.
- Content Library.
- Corpus Intelligence.
- Structuring Orchestration.
- Learning Content.
- Practice and Evaluation.
- Learner Model and Planning.

The Processing Node is a separate deployable. Cloud model providers, object storage, job transport, relational persistence, vector indexing, and Apple/NVIDIA runtimes are adapters at real seams.

Phase F chooses physical paths and languages. Until then, task references to module names are logical ownership references, not claims that packages already exist.

### 4.2 Versioned contracts

At minimum, implementation must define versioned machine-readable contracts for:

- Source-package and source-asset manifests.
- Structuring job and result manifests.
- Source Evidence and quality findings.
- Structured Draft and Assessment Item interchange.
- Agent tool inputs and outputs.
- Learning Session Plan, Attempt, and Evaluation interchange.
- Corpus Snapshot, cluster membership, and Coverage Report artifacts.

Vendor or model-specific types must not enter domain contracts.

### 4.3 Observable run artifacts

Every UAT run must publish an atomic, self-describing artifact bundle under an ignored run root selected in Phase F. The required logical contents are:

```text
run_manifest.json
input_manifest.json
artifact_manifest.json
quality_findings.json
errors.json
audit_events.jsonl
metrics.json
artifacts/
```

Applicable runs also include source overlays, transcripts with time ranges, structured drafts, review decisions, published content snapshots, attempts, evaluations, mastery estimates, review plans, session plans, cluster memberships, and coverage reports.

Every manifest binds schema version, run identity, source digests, content versions, model and prompt versions where applicable, and artifact hashes.

### 4.4 Test layers

- **Domain tests:** Pure invariants and state transitions through module interfaces.
- **Contract tests:** Schema compatibility across cloud modules, Processing Nodes, model adapters, and web clients.
- **Integration tests:** Relational, object, vector, job-transport, media, and migration behaviour using local substitutes.
- **Isolation tests:** Two-Institution tests across relational, object, vector, media, export, count, and error paths.
- **Controlled UAT:** Small committed synthetic or sanitized fixtures with deterministic expected results.
- **Real-sample UAT:** Read-only source material with ignored outputs and reviewable visual/audio artifacts.
- **Runtime contract tests:** The same job and artifact contract on Apple Silicon and NVIDIA profiles.
- **Historical replay tests:** Exact version resolution after supersession, withdrawal, model changes, and re-evaluation.

### 4.5 Verification command policy

No verified build or test commands exist today. Phase F must create a cross-platform command surface and record exact commands before later Slices begin. It must include commands for:

- Formatting, linting, static analysis, and all deterministic tests.
- Database migration and rollback checks.
- Contract validation.
- Each Slice UAT.
- Corpus snapshot and coverage validation.
- Apple Silicon and Windows/NVIDIA runtime contract checks.
- Final full Gate execution.

Proposed commands must not be reported as working until executed successfully in the repository.

## 5. Phase F — Engineering and decision baseline

### Objective

Create the smallest reproducible engineering baseline needed to implement and verify Slice 1 without pre-building later product features.

### Dependencies

Accepted Product Spec, architecture, domain language, and ADR-0001 through ADR-0003.

### Tasks

#### F-01 — Reconcile local and remote repository state

- Re-run the read-only remote-ref check.
- If the remote remains empty and Git setup is authorized, initialize only the exact TOEFLex root and attach the declared origin.
- Create ignore rules before any staging so `sample_data/`, `.DS_Store`, local secrets, caches, databases, downloaded models, UAT runs, transcripts, and learner recordings cannot be committed accidentally.
- Inventory the exact design documents intended for tracking.
- Do not commit or push without separate authorization.

**Stop:** If the remote advertises refs, stop and inspect/reconcile its history before initialization or staging.

#### F-02 — Resolve deferred implementation decisions

Run bounded spikes and record accepted decisions for:

- Cloud-control-plane language and framework.
- Web-client language, framework, and media strategy.
- Relational database and migration mechanism.
- Relational vector capability and projection mechanism.
- Object-storage interface and local test substitute.
- Durable job/workflow mechanism and local test substitute.
- Identity and session approach.
- Agent framework and cloud-model adapter.
- Processing Node packaging and Apple/NVIDIA runtime strategy.
- Dependency lock, secrets, configuration, and update policy.

Choices with meaningful lock-in require new ADRs. A spike is complete only when it reports the tested version, command, fixture, observable result, limitation, and reason for acceptance or rejection.

**Stop:** Do not select a model or framework solely from documentation claims; hardware- and sample-relevant decisions require a runnable spike.

#### F-03 — Establish the workspace and module seams

- Create one cloud-control-plane deployable containing the seven logical modules.
- Create one separately deployable Processing Node package.
- Create one web workspace, without feature UI beyond a health shell.
- Create shared versioned contracts without importing vendor model types into domain code.
- Create test roots for domain, contract, integration, isolation, UAT, and runtime-contract tests.
- Avoid empty pass-through packages that expose internal storage or parser details.

#### F-04 — Establish the development and verification command surface

- Add locked dependency management and reproducible setup instructions for macOS and Windows.
- Add formatting, linting, static analysis, deterministic tests, contract validation, and migration checks.
- Add a single aggregate check command.
- Add a Gate runner that writes a run manifest and returns non-zero on any failed requirement.
- Record exact verified commands in a repository development-baseline document.

#### F-05 — Establish fixture and real-sample handling

- Keep `sample_data/` read-only and ignored.
- Commit only small synthetic or explicitly sanitized fixtures.
- Store real-sample selection as paths, hashes, and expected evidence under ignored UAT configuration, not copied source content.
- Create a preflight that rejects `.DS_Store`, missing inputs, changed source hashes, writable-source assumptions, or tracked UAT outputs.
- Ensure no fixture or log contains credentials, unrelated private data, or unapproved source material.

#### F-06 — Establish local persistence substitutes and migrations

- Provide local relational, object, vector, and job-transport adapters sufficient for Slice 1.
- Make the relational store authoritative; vector state must remain disposable and rebuildable.
- Add migration apply, rollback, and clean-rebuild tests.
- Add an outbox or equivalent durable projection contract without prematurely implementing all projections.

#### F-07 — Establish observability and error vocabulary

- Define structured identifiers, trace context, idempotency context, quality findings, and error classifications.
- Ensure logs exclude raw private content and learner responses by default.
- Define atomic artifact publication so failed runs cannot appear complete.

### Deliverables

- Reconciled repository provenance.
- Accepted technology and deployment decisions.
- Minimal workspace and module layout.
- Locked dependencies and verified command surface.
- Versioned contract skeletons.
- Fixture, ignore, configuration, migration, and artifact-publication baselines.

### Foundation Gate

Pass only when:

- The remote/local state is understood and documented.
- `sample_data/`, `.DS_Store`, models, secrets, databases, and run outputs are excluded from tracking.
- The aggregate check command succeeds from a clean setup.
- Migrations apply, roll back, and rebuild locally.
- Contract validation and an atomic sample run succeed.
- The cloud control plane and Processing Node remain separate deployables behind a versioned contract.
- No later-Slice feature has been implemented speculatively.

## 6. Slice 1 — Controlled institution-private Reading loop

### Objective

Prove the principal business loop through one controlled Reading Assessment Item without OCR, ASR, vector search, agents, or real source processing:

```text
private Source Package
-> Structured Draft fixture with Source Evidence
-> submit and self-review as separate actions
-> publish Private Content
-> Learning Session
-> immutable Attempt
-> deterministic Evaluation
-> Mastery Estimate and Review Plan
-> next Learning Session Plan
```

### Dependencies

Foundation Gate.

### Tasks

#### S1-01 — Implement minimum domain contracts and invariants

- Institution, User, Membership, and required roles.
- Source Package, Source Asset, Source Evidence, Structured Draft, and quality findings.
- Assessment Item, Stimulus, Response Spec, Scoring Spec, Learning Objective, and Content Version.
- Learning Session Plan, Learning Session, Attempt, Evaluation, Mastery Estimate, and Review Plan.
- Immutable identities, explicit versions, and state transitions.

#### S1-02 — Implement institution authorization at the module interfaces

- Create test Institutions A and B.
- Require explicit actor and institution context on every private operation.
- Permit the same User to submit and approve, while recording two distinct audit events.
- Reject unreviewed publication and cross-Institution reads.

#### S1-03 — Implement the private content lifecycle

- Accept a controlled Source Package manifest and prebuilt Structured Draft.
- Preserve raw fixture values separately from reviewed canonical values.
- Submit, return, approve, publish, supersede, and withdraw a Content Version.
- Require Source Evidence and absence of blocking findings before publication.
- Keep publication authority inside the Content Library interface.

#### S1-04 — Implement deterministic Reading practice and evaluation

- Deliver only exact authorized published versions.
- Accept one immutable response submission.
- Evaluate through the validated Scoring Spec.
- Make repeated submission and repeated evaluation behaviour explicit and idempotent.

#### S1-05 — Implement minimum learner-state feedback

- Apply the Evaluation to a deterministic Mastery Estimate.
- Create a Review Plan.
- Produce a next Learning Session Plan that demonstrably uses the updated state.
- Do not introduce a cloud planning agent yet.

#### S1-06 — Implement one top-level controlled UAT seam

Run the entire Slice from one request or command and atomically produce:

- Submitted package and draft snapshots.
- Review and publication events.
- Published content snapshot.
- Learning Session Plan and delivered session.
- Attempt and deterministic Evaluation.
- Mastery Estimate, Review Plan, and next plan.
- Audit, quality, error, metrics, and hash manifests.

#### S1-07 — Verify rejection and replay paths

- Missing Source Evidence blocks publication.
- Blocking quality findings prevent publication.
- Institution B cannot discover Institution A's content through list, identifier, count, or error behaviour.
- Self-review records two actions.
- Supersession does not change the historical session.
- Repeating the UAT request does not duplicate canonical records.

### Slice 1 Gate

Pass only when the controlled UAT artifact bundle proves the complete Reading loop, two-Institution isolation, explicit self-review, deterministic evaluation, learner-state update, next-plan selection, version replay, and idempotent rerun.

### Stop conditions

- Do not add real OCR/ASR or a Processing Node implementation.
- Do not add public content promotion.
- Do not add agents or vector retrieval.
- Do not build complete web experiences.
- Do not claim four-skill or MVP completion.

## 7. Slice 2 — Processing Node contract and real Reading structuring

### Objective

Replace the prebuilt Reading draft with one real read-only PDF or DOCX source package processed through the cloud-to-local job contract on the Apple Silicon profile.

### Dependencies

Slice 1 Gate and accepted Phase F runtime decisions.

### Tasks

#### S2-01 — Finalize structuring job and result contracts

- Versioned discovery/publication quality profile.
- Required capabilities and supported schema versions.
- Institution, trace, lease, attempt, and idempotency context.
- Task-scoped input/output access descriptors.
- Result manifest, artifact hashes, Source Evidence, quality findings, runtime versions, and failure diagnostics.

#### S2-02 — Implement the orchestration lifecycle

- Register Processing Node identity and capability.
- Lease only compatible work.
- Heartbeat, progress, expiry, retry, cancellation, and terminal states.
- Idempotent result acceptance and rejection of partial or stale manifests.

#### S2-03 — Implement the outbound Processing Node loop

- Pull work; expose no general inbound control port.
- Dispatch only registered task handlers.
- Fetch task-minimal assets with short-lived access.
- Stage outputs, publish an atomic manifest, and clean temporary material.
- Block new sensitive work after cleanup failure.

#### S2-04 — Benchmark and select minimum Reading perception adapters

- Native DOCX/PDF parsing where available.
- OCR fallback for scanned page regions.
- Layout and reading-order recovery sufficient for the selected fixture.
- Source page/region mapping and a visual overlay.
- Quality, memory, latency, and reproducibility results on the M1 Max profile.

Model/framework choice remains behind an adapter and must not leak into domain contracts.

#### S2-05 — Integrate draft creation without automatic publication

- Convert the result manifest into an unpublished Structured Draft.
- Keep raw/model output separate from canonical reviewed values.
- Route ambiguity, missing answers, duplicate pages, and unsupported structure into quality findings.
- Reuse Slice 1 review, publication, practice, and evaluation interfaces.

#### S2-06 — Verify failure, retry, and provenance

- Worker crash and lease expiry.
- Duplicate result resubmission.
- Changed source hash.
- Bad coordinates or missing page evidence.
- Partial upload and cleanup failure.
- Deterministic rerun within documented model limits.

### Observable artifacts

- Source inventory with hashes.
- Job and attempt manifests.
- Extracted native text and/or OCR blocks.
- Page images and Source Evidence overlay.
- Structured Draft and quality findings.
- Processing metrics and model/runtime versions.
- Reused Slice 1 publication and learning-loop artifacts.

### Slice 2 Gate

Pass only when one real Reading package travels through a leased Processing Node job to a reviewable Structured Draft with exact Source Evidence, observable overlays, idempotent retry, atomic artifacts, cleanup evidence, and the previously verified business loop.

### Stop conditions

- Do not generalize one fixture into a claim of corpus support.
- Do not guess missing answers or evidence.
- Do not download or adopt a larger model when the accepted hardware profile cannot run it within the recorded resource envelope.
- Do not proceed to corpus ranking if source identities and evidence are unstable.

## 8. Slice 3 — Corpus discovery, same-question clustering, and planned scope

### Objective

Create a reproducible Corpus Snapshot from the full read-only sample corpus, discover Question Occurrences across all four sections, review same-question clusters, and derive an accepted Corpus-Derived Blueprint with at least 80% planned coverage per section. This Slice does not claim publication-ready coverage.

### Dependencies

Slice 2 Gate and sufficient discovery adapters to inspect every supported source format without publishing it.

### Tasks

#### S3-01 — Freeze the corpus inventory

- Inventory every eligible source path, size, media type, digest, and source-package relationship.
- Reject `.DS_Store`, temporary files, unpacking debris, and unexplained input changes.
- Record unsupported archives or codecs as explicit findings.
- Assign an immutable Corpus Snapshot identity.

#### S3-02 — Establish Exam Occurrences and raw duplication

- Separate independent examination sets/sittings from file copies and alternate formats.
- Create Raw Duplicate Groups using source identity and reviewed evidence.
- Preserve all Source Assets even when they do not increase frequency.

#### S3-03 — Run broad discovery processing

- Extract coarse text, media metadata, speech text, and candidate item/stimulus boundaries.
- Assign Reading, Listening, Speaking, or Writing with evidence.
- Block blueprint acceptance when an occurrence lacks reliable section assignment.
- Keep discovery output unpublished.

#### S3-04 — Create Question Occurrences and candidate features

- Preserve every original occurrence and source location.
- Generate similarity features from original content, stimulus, response, and answer evidence.
- Keep item form and Learning Objective metadata distinct from same-original similarity.

#### S3-05 — Implement the rebuildable scoped vector projection

- Project canonical occurrence versions into the vector index.
- Include effective Content Scope and canonical version.
- Prove that dropping and rebuilding the index changes no canonical record.
- Prohibit institution-facing cross-private similarity.

#### S3-06 — Produce and review Question Cluster candidates

- Generate candidates; do not auto-accept membership.
- Provide side-by-side source evidence, similarity reasons, and confidence.
- Enforce one primary membership per clustering version and prohibit cross-section clusters.
- Retain rejected candidate decisions to make reruns explainable.

#### S3-07 — Derive the Blueprint and Coverage Report

- Rank reviewed clusters by valid Question Occurrence count, not file count.
- Report unresolved occurrences in the denominator.
- Select clusters separately by section until planned coverage reaches at least 80%.
- Report planned and publication-ready coverage separately; publication-ready remains below target until later Slices.
- Bind the report to snapshot, clustering, policy, and source digests.

#### S3-08 — Verify reproducibility and anti-gaming rules

- Same inputs and accepted membership decisions reproduce ranking and coverage.
- Raw duplicates do not change frequency.
- Adding an unresolved occurrence lowers or preserves coverage; it cannot increase it.
- Omitting an unassigned-section occurrence fails the Gate.
- Vector outage does not remove canonical occurrences or authorization state.

### Slice 3 Gate

Pass only when the frozen Corpus Snapshot, reviewed cluster memberships, ranked clusters, planned Coverage Report, unresolved denominator, and Blueprint are reproducible and each section reaches at least 80% planned coverage.

### Stop conditions

- Do not describe corpus frequency as examination probability.
- Do not merge original occurrences into a synthetic representative question.
- Do not accept clusters based only on item form or Learning Objective.
- Do not enter publication production while section assignment or snapshot identity is unresolved.

## 9. Slice 4 — Representative four-skill publication and evaluation

### Objective

Complete one representative, reviewed, published, and learner-usable vertical path in each section using clusters selected by the Blueprint. This proves four-skill completeness before scaling to 80% publication-ready coverage.

### Dependencies

Slice 3 Gate, validated Processing Node job contract, and accepted model/runtime benchmark results for required modalities.

### Tasks

#### S4-01 — Deepen Reading publication processing

- Process one selected Reading cluster with materially distinct variants.
- Associate validated answer keys, evidence, quality findings, and review history.
- Reuse deterministic practice and evaluation from Slice 1.

#### S4-02 — Implement Listening publication and practice

- Segment and version audio stimuli.
- Preserve source time ranges and transcript evidence.
- Deliver playable authorized media.
- Accept the declared response and evaluate deterministically.

#### S4-03 — Implement Speaking publication and response capture

- Structure text/audio prompts and formative rubrics.
- Capture and immutably store a recorded response.
- Create a versioned transcript with time-aligned evidence and quality findings.

#### S4-04 — Implement Writing publication and response capture

- Structure text/audio prompts and formative rubrics.
- Capture and immutably store a written response.
- Preserve exact prompt, stimulus, response, and rubric versions.

#### S4-05 — Implement formative Speaking and Writing evaluation

- Use a cloud-model port with a mock adapter for deterministic tests.
- Constrain output to a versioned feedback schema.
- Cite observable response or transcript evidence.
- Report strengths, improvement areas, actionable next steps, and uncertainty.
- Prohibit official or official-equivalent TOEFL score claims.
- Re-evaluation creates a new Evaluation version.

#### S4-06 — Apply common review and publication rules

- Require review of all canonical content before learner visibility.
- Allow institution self-review as separate audited actions.
- Block missing evidence and blocking findings.
- Preserve exact historical versions after supersession or withdrawal.

#### S4-07 — Run representative four-skill UAT

- Deliver one Learning Session covering Reading, Listening, Speaking, and Writing.
- Produce two deterministic objective Evaluations and two evidence-based Formative Evaluations.
- Resolve every stimulus, response, rubric, model, and source version from the artifact bundle.

### Slice 4 Gate

Pass only when all four representative paths are reviewable and learner-usable, objective evaluation is deterministic, formative feedback is evidence-based and non-official, media access is scoped, re-evaluation is append-only, and historical replay succeeds.

### Stop conditions

- Do not claim 80% publication-ready coverage.
- Do not expose a numeric official-score prediction.
- Do not show feedback when required evidence or schema validation fails.
- Do not make model output canonical source content.

## 10. Slice 5 — Constrained content-enrichment agent

### Objective

Generate reviewed Explanations, Hint Sequences, Teaching Activities, and Learning Objective assignments for exact published Assessment Item versions without granting the agent publication or canonical-edit authority.

### Dependencies

Slice 4 Gate and accepted Agent Runtime decisions from Phase F.

### Tasks

#### S5-01 — Define the agent tool seam

- Versioned typed tools for authorized content reads and unpublished proposal creation.
- Explicit actor, Institution, trace, idempotency, input-version, and tool-schema context.
- Structured unauthorized, not-found, conflict, unsupported, and review-required outcomes.

#### S5-02 — Implement Content Enrichment Agent orchestration

- Read only exact approved item drafts or published versions and permitted references.
- Generate proposals with model, prompt, tool, and input versions.
- Preserve uncertainty and failed-tool state.
- End write authority at unpublished proposal creation.

#### S5-03 — Implement derived-content review and publication

- Keep canonical and derived review lifecycles independent.
- Institution Reviewers publish institution-private derived content.
- Platform Reviewers publish public derived content.
- Permit private learning content on a public Assessment Item without changing that item.

#### S5-04 — Verify prohibited capabilities

- No arbitrary SQL, filesystem, shell, network, credentials, role management, review approval, or publication tools.
- No canonical item, stimulus, answer-key, or Scoring Spec mutation.
- Cross-Institution reads and similarity are rejected without content leakage.

#### S5-05 — Run enrichment UAT

For one accepted item in each section, generate, review, publish, and replay:

- Explanation.
- Hint Sequence.
- Teaching Activity.
- Learning Objective assignment.

### Slice 5 Gate

Pass only when exact versions and generation provenance are visible, every learner-visible proposal is human-reviewed, agent failure is reviewable, canonical hashes are unchanged, publication is impossible through agent tools, and public/private authority is enforced.

## 11. Slice 6 — Learner model, review planning, and constrained session planning

### Objective

Deepen the Slice 1 learner-state rules into a four-skill evidence model and introduce the constrained Learning Planning Agent.

### Dependencies

Slice 5 Gate and representative four-skill Evaluations.

### Tasks

#### S6-01 — Version the mastery policy

- Map deterministic and formative Evaluation evidence to Learning Objectives.
- Preserve supporting Attempt and Evaluation versions.
- Avoid treating a single response as permanent mastery.
- Recalculation creates a new derived version without rewriting history.

#### S6-02 — Implement the Review Plan

- Derive review work from Attempts, Evaluations, Mastery Estimates, and timing policy.
- Represent unresolved and due states explicitly.
- Keep the wrong-question experience as a projection, not a copied content library.

#### S6-03 — Define the planning tool seam

- Authorized access to one learner's goals, history, mastery, review priorities, instructor constraints, and institution-visible content.
- Proposal-only output for a versioned Learning Session Plan.
- No direct write to Attempt, Evaluation, mastery, content, role, or publication state.

#### S6-04 — Implement constrained planning and deterministic fallback

- Use the agent to propose selection and ordering.
- Validate content visibility, exact versions, section support, and instructor constraints before acceptance.
- On model/tool failure, produce an explicit failure or a documented deterministic fallback; never fabricate successful planning.

#### S6-05 — Verify the repeated learning loop

- Complete an initial four-skill session.
- Update mastery and review work.
- Create a second plan that demonstrably selects content from updated state.
- Replay both sessions after content supersession and model-version change.

### Slice 6 Gate

Pass only when learner-state changes are evidence-linked and versioned, the Review Plan is derived rather than copied, the planning agent cannot mutate protected records, the next plan uses updated state, failures are explicit, and historical replay remains exact.

## 12. Slice 7 — Multi-role web experiences and public/private governance

### Objective

Expose the verified module interfaces through the minimum web experiences needed for platform operations, institution content work, instructors, and learners.

### Dependencies

Slice 6 Gate and stable module interfaces. Web work must not become a second implementation of business rules.

### Tasks

#### S7-01 — Institution and role administration

- Institution creation and membership-role management.
- Explicit active-Institution context.
- Platform Administrator role without implicit publication power.

#### S7-02 — Institution content workspace

- Source Package submission and job progress.
- Source Evidence and overlay inspection.
- Structured Draft correction without overwriting raw/model values.
- Quality finding resolution.
- Separate submit and review actions, including self-review.
- Private publication, supersession, and withdrawal.

#### S7-03 — Cluster and coverage workspace

- Side-by-side same-question membership review.
- Reviewed acceptance/rejection evidence.
- Planned and publication-ready coverage by section.
- Visible unresolved denominator and blocking section assignments.

#### S7-04 — Platform public-content governance

- Platform public review and publication.
- Private-to-public Promotion Candidate workflow.
- A new platform-owned version rather than an in-place scope flip.
- Institution-private derived content overlays without public-item mutation.

#### S7-05 — Learner experience

- Deliver exact-version Reading, Listening, Speaking, and Writing content.
- Accessible media playback, response recording, and written-response capture.
- Explanation, hints, teaching activities, Formative Evaluation, and Review Plan.
- No official-score language.

#### S7-06 — Instructor experience

- Learner progress and evidence-linked formative feedback.
- Instructor constraints used by planning.
- No cross-Institution learner or content visibility.

#### S7-07 — End-to-end isolation and media tests

- Institutions A and B each have private content, derived content, learners, and response media.
- Test lists, direct identifiers, search, vector similarity, counts, signed media access, exports, caches, and error detail.
- Public content is available to both under policy.

### Slice 7 Gate

Pass only when all roles can complete their required workflows through the same module interfaces already tested, no business invariant exists only in client code, public/private promotion authority is correct, and two-Institution end-to-end isolation passes.

## 13. Slice 8 — Per-section 80% publication-ready coverage and runtime parity

### Objective

Process, review, and publish selected clusters in frequency order until Reading, Listening, Speaking, and Writing each reach at least 80% publication-ready cumulative coverage, while proving the common Processing Node contract on both supported hardware profiles.

### Dependencies

Slice 7 Gate, accepted Corpus-Derived Blueprint, stable publication adapters for all four sections, available Institution/Platform Reviewers, and access to both supported hardware profiles.

### Tasks

#### S8-01 — Freeze the production campaign inputs

- Reconfirm Corpus Snapshot, clustering version, Coverage Policy, selected clusters, content ownership, and reviewer assignments.
- Reconfirm source digests and exclude changed/unexplained assets.
- Estimate processing and human-review workload without changing the 80% rule.

#### S8-02 — Execute selected clusters in ranked batches

- Process each section in descending cluster frequency.
- Preserve every original occurrence and materially distinct variant.
- Require reviewed canonical items and resolved membership evidence before a cluster contributes to publication-ready coverage.
- Publish atomic batch manifests and update Coverage Reports after each batch.

#### S8-03 — Close quality findings without guessing

- Route missing, conflicting, degraded, unsupported, and ambiguous findings to reviewers.
- Keep unresolved occurrences in the denominator and outside the numerator.
- If one section remains below 80%, continue that section even if others pass.

#### S8-04 — Implement and verify NVIDIA/Windows runtime adapter

- Satisfy the same versioned job and artifact contracts used by Apple Silicon.
- Record model/runtime differences without leaking them into domain contracts.
- Run the same acceptance corpus and compare schema, evidence, quality, and deterministic fields.
- Document acceptable nondeterministic differences for model-derived fields.

#### S8-05 — Run interruption and capacity tests on both profiles

- Lease expiry, worker crash, restart, duplicate submission, cleanup failure, and reassignment.
- Memory exhaustion and unsupported capability.
- Partial artifact rejection and cloud recovery.

#### S8-06 — Accept publication-ready Coverage Reports

- Reading at least 80%.
- Listening at least 80%.
- Speaking at least 80%.
- Writing at least 80%.
- Planned and publication-ready values reported separately.
- Unresolved and unassigned-section findings visible.

### Slice 8 Gate

Pass Product Spec Gates A, B, and F in full. Stop processing when all four sections independently reach at least 80% publication-ready coverage; do not process the final low-frequency remainder merely to pursue 100%.

### Stop conditions

- Stop if the Corpus Snapshot or coverage denominator changes; create a new snapshot/version instead.
- Stop if reviewers cannot validate a materially distinct variant.
- Stop if either hardware profile cannot satisfy the common contract; do not weaken the contract for one runtime.
- Stop on evidence that private content influenced another Institution's candidates or counts.

## 14. Phase 9 — Operational hardening and final MVP UAT

### Objective

Prove the full accepted Product Spec and architecture under production-like failure, isolation, replay, recovery, and observability conditions. Produce a deployment candidate but do not deploy without separate authorization.

### Dependencies

Slice 8 Gate.

### Tasks

#### P9-01 — Migration, backup, restore, and vector rebuild

- Upgrade from the previous accepted schema state.
- Roll back where supported and document irreversible migrations.
- Restore relational and object state to a clean environment.
- Drop and rebuild the vector index without canonical loss.
- Verify projection lag and repair observability.

#### P9-02 — Retention and cleanup

- Apply established source, artifact, temporary-worker, and learner-response retention rules.
- Prove authorized deletion or withdrawal does not corrupt immutable audit and historical references.
- Verify Processing Node cleanup and quarantine behaviour.

#### P9-03 — Security and tenant-isolation regression

- Repeat two-Institution tests across every persistence and delivery path.
- Test role escalation, active-Institution confusion, direct identifiers, signed media, caches, exports, background jobs, vector filtering, and diagnostic access.
- Verify agents and Processing Nodes cannot publish or change authorization.

#### P9-04 — Historical replay and model rollout

- Replay sessions after content supersession/withdrawal.
- Retain original and re-evaluated results.
- Reproduce generation inputs and versions.
- Verify a new model or prompt does not silently change prior content, feedback, mastery, or coverage.

#### P9-05 — Observability and failure operations

- Exercise queue backlog, unavailable Processing Nodes, model-provider failure, object-store failure, vector lag, media failure, and resource exhaustion.
- Confirm structured errors, retry ownership, operator signals, and no private-content leakage in telemetry.

#### P9-06 — Final full-product UAT

Execute Product Spec Gates A through G and architecture acceptance in one versioned campaign. Produce:

- Gate-by-Gate pass/fail report.
- Exact commands and environment versions.
- Artifact and source digests.
- Four section Coverage Reports.
- Two-Institution isolation report.
- Apple/NVIDIA runtime contract report.
- Historical replay report.
- Known limitations, unresolved findings, and deployment blockers.

#### P9-07 — Prepare deployment candidate

- Reproducible build artifacts and configuration schema.
- Migration and rollback runbook.
- Processing Node installation and update runbooks for macOS and Windows.
- Secrets, monitoring, backup, restore, and incident runbooks.
- No embedded source material, credentials, private logs, or local model caches.

### Final MVP Gate

MVP is complete only when every Product Spec Gate A through G and every architecture-acceptance condition passes with evidence. A deployment candidate is not authorization to deploy, publish, push, or announce the product.

## 15. Requirement traceability

| Spec area | Primary implementation Slice | Final verification |
| --- | --- | --- |
| TEN-001 through TEN-004 | Slice 1, Slice 7 | Slice 7 Gate, P9-03 |
| CON-001 through CON-005 | Slice 1, Slice 2, Slice 4 | Slice 8 Gate, P9-04 |
| CLU-001 through CLU-005 | Slice 3 | Slice 8 Gate |
| REV-001 through REV-005 | Slice 1, Slice 5, Slice 7 | Slice 7 Gate, Slice 8 Gate |
| LRN-001 through LRN-007 | Slice 1, Slice 4, Slice 6, Slice 7 | Slice 6 Gate, P9-06 |
| AGT-001 through AGT-005 | Slice 5, Slice 6 | Slice 5 Gate, P9-03 |
| Auditability and replay | All Slices | Product Gate G, P9-04 |
| Idempotency and recovery | Slice 1, Slice 2 | Slice 8 Gate, P9-05 |
| Apple/NVIDIA compatibility | Slice 2, Slice 8 | Product Gate F |
| Publication-ready 80% per section | Slice 3, Slice 8 | Product Gate A and B |

## 16. Gate dependency matrix

| Gate | Prerequisite | Unlocks |
| --- | --- | --- |
| Foundation Gate | Accepted design baseline | Slice 1 |
| Slice 1 Gate | Foundation Gate | Slice 2 |
| Slice 2 Gate | Slice 1 Gate | Slice 3 |
| Slice 3 Gate | Slice 2 Gate | Slice 4 |
| Slice 4 Gate | Slice 3 Gate | Slice 5 |
| Slice 5 Gate | Slice 4 Gate | Slice 6 |
| Slice 6 Gate | Slice 5 Gate | Slice 7 |
| Slice 7 Gate | Slice 6 Gate | Slice 8 |
| Slice 8 Gate | Slice 7 Gate | Phase 9 |
| Final MVP Gate | Slice 8 Gate | Deployment decision |

## 17. Cross-cutting stop conditions

Stop the active Slice and request a decision when any of the following occurs:

- A requested implementation contradicts the accepted Product Spec, architecture, domain language, or ADR.
- The remote repository gains history that has not been reconciled with the local workspace.
- A command would modify, delete, move, unpack into, or stage `sample_data/` or unrelated user data.
- Source authorization or retention rules cannot be enforced by the proposed workflow.
- A model output would need to overwrite raw or reviewed canonical data.
- An agent would require arbitrary SQL, filesystem, shell, network, credentials, publication, review, or role-management authority.
- Institution-private data could affect another Institution's search, similarity, recommendation, count, export, media access, cache, log, or error detail.
- A coverage result depends on excluding unresolved occurrences or changing a frozen snapshot silently.
- Speaking or Writing output is presented as an official or official-equivalent score.
- Publication would occur without explicit review.
- One Processing Node runtime requires a different domain or artifact contract.
- A Gate has failed and the proposed next work belongs to a dependent Slice.
- Completion would require an unapproved commit, push, pull request, deployment, external publication, paid resource, or credential change.

## 18. Next execution milestone

Phase F completed on 2026-08-24 with the remote/local provenance, accepted technology decisions, locked command surface, ignore and fixture policy, contract and module layout, migration checks, atomic sample run, real-sample preflight, and Foundation Gate evidence recorded in `docs/development/` and ignored Gate manifests. Slice 1 completed on 2026-08-24 with the controlled institution-private Reading loop, exact-version persistence and replay, deterministic evaluation and learner-state feedback, durable audit metadata, idempotent atomic UAT, and Gate S1 evidence recorded in `docs/development/slice1-baseline.md` and ignored Gate manifests. Slice 2 completed on 2026-08-24 with strict Processing Node and artifact contracts, authenticated outbound orchestration, atomic local execution and cleanup recovery, measured Apple PDFKit/Vision Reading perception, review-only Structured Draft ingestion, exact Source Evidence, deterministic retry and failure coverage, and Gate S2 evidence recorded in `docs/development/slice2-baseline.md` and ignored Gate manifests.

The next separately authorized implementation session may execute **Slice 3 only**. It must reuse the established contracts, module interfaces, read-only source policy, and review boundaries and may add only the reproducible corpus discovery, same-question clustering, review, and planned-scope work defined by Slice 3; publication-ready coverage, agents, public-content promotion, full web experiences, and later-Slice work remain out of scope.
