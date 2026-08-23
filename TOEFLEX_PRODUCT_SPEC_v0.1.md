# TOEFLex Product Specification v0.1

- **Status:** Accepted design baseline
- **Last updated:** 2026-08-24
- **Product form:** Multi-tenant platform for TOEFL training institutions
- **Normative scope:** Product goals, business rules, MVP scope, and acceptance criteria

This document is the source of truth for what TOEFLex v0.1 must deliver. Technical structure is described in [TOEFLEX_SYSTEM_ARCHITECTURE_v0.1.md](./TOEFLEX_SYSTEM_ARCHITECTURE_v0.1.md); canonical domain language is defined in [CONTEXT.md](./CONTEXT.md).

## 1. Product goal

TOEFLex converts authorized TOEFL sample materials into traceable, reviewable, and reusable assessment content, then uses that content to help learners practise, receive feedback, and revisit weaknesses across Reading, Listening, Speaking, and Writing.

The product serves training institutions. It combines a platform public content library with institution-private content, while keeping institution data isolated.

The core product loop is:

1. An institution submits source materials.
2. A structuring workflow extracts draft assessment content and provenance.
3. An agent generates explanations, hints, and teaching activities without modifying the canonical source item.
4. An authorized reviewer publishes approved content.
5. A learner completes a planned learning session.
6. The platform records the attempt, evaluates it, updates the learner model, and schedules review.
7. The next learning session uses the updated learner state.

## 2. Product principles

### 2.1 Source fidelity

Raw source assets remain immutable. Every published assessment item must retain evidence linking it to the relevant source file, page, region, or media time range.

### 2.2 Human-controlled publication

MVP content cannot reach learners without an explicit human review and publication action. The submitter may also be the reviewer, but submission and review remain separate, audited actions.

### 2.3 Canonical content is not agent-authored

Agents may produce explanations, hint sequences, teaching activities, learning-objective assignments, and learning plans. Agents must not rewrite a canonical assessment item, its source stimulus, its answer key, or its scoring specification.

### 2.4 Versioned derivation

Published content, agent-generated content, clustering results, evaluations, and learner-state derivations are versioned. A new result does not overwrite the version previously shown to a learner.

### 2.5 Four-skill completeness

MVP must close the content-to-learning loop for Reading, Listening, Speaking, and Writing. Scope within each section is selected by corpus-derived frequency rather than by attempting complete coverage of all observed content.

### 2.6 Tenant isolation

Institution-private content, learner data, and operational metadata must not be disclosed to another institution, including indirectly through search, similarity, deduplication, counts, or error messages.

## 3. Actors and roles

### 3.1 Platform Administrator

Manages institutions, platform policy, processing capacity, and operational access. Platform administration does not by itself grant permission to publish public content.

### 3.2 Platform Reviewer

Reviews and publishes platform public content. Reviews any request to promote institution-private content into the public library.

### 3.3 Institution Administrator

Manages the institution, its memberships, and role assignments.

### 3.4 Institution Content Editor

Submits source packages, inspects structured drafts, corrects draft content, and submits content for review.

### 3.5 Institution Reviewer

Reviews and publishes institution-private assessment content and institution-private agent-generated learning content. The same user may hold the editor and reviewer roles.

### 3.6 Instructor

Assigns or recommends learning work and inspects learner progress and formative feedback within the institution.

### 3.7 Learner

Completes learning sessions, submits responses, receives feedback, and revisits scheduled material.

One user may hold multiple roles. MVP does not require two-person approval.

## 4. Content scopes and publication authority

TOEFLex supports two published content scopes.

### 4.1 Platform public content

- Available to authorized institutions on the platform.
- Published only by a Platform Reviewer.
- Has a platform-owned canonical version.
- Cannot be modified by an institution.
- May receive institution-private explanations, hints, and teaching activities without changing the public canonical item.

### 4.2 Institution-private content

- Visible only within the owning institution.
- Submitted, reviewed, and published under that institution's authority.
- Published by an Institution Reviewer.
- May be submitted for promotion to the platform public library.

Promotion does not change the private item in place. It creates a promotion candidate that must be reviewed and published by a Platform Reviewer as a platform-owned version.

Platform review is not required for ordinary institution-private publication. Platform intervention may still suspend content when required by established authorization, security, or retention policy.

## 5. Canonical assessment model

An **Assessment Item** is the common unit across all four sections. It may reference one or more **Stimuli**, declares an expected response through a **Response Spec**, and declares its evaluation rule through a **Scoring Spec**.

| Section | Typical stimulus | Response | MVP evaluation |
| --- | --- | --- | --- |
| Reading | Text, image, or table | Selected or ordered response | Deterministic answer evaluation |
| Listening | Audio and aligned time ranges | Selected response | Deterministic answer evaluation |
| Speaking | Text and/or audio prompt | Recorded response | Formative, rubric-based feedback |
| Writing | Text and/or audio prompt | Written response | Formative, rubric-based feedback |

Each published item must include:

- Section and observed item form.
- Stimulus relationships and presentation order.
- Response requirements.
- Answer key or formative scoring specification, as applicable.
- Source evidence.
- Content scope, owner, version, and publication state.
- Review record.
- Quality flags for missing, ambiguous, conflicting, duplicated, or degraded source material.

## 6. Corpus-derived MVP scope

### 6.1 Purpose

MVP scope is derived from the observed sample corpus. It is not an official exam blueprint and must not be described as an estimate of real-world exam probability.

### 6.2 Scope derivation

For a frozen **Corpus Snapshot**, the platform must:

1. Discover candidate assessment items from all eligible source material.
2. Distinguish raw duplicate assets from independent question occurrences.
3. Group same or substantially similar original questions into versioned **Question Clusters**. A shared item form or Learning Objective alone is not sufficient for membership, and a cluster cannot cross examination sections.
4. Preserve each original question and its evidence; clustering must not replace originals with a synthetic representative question.
5. Count cluster frequency using valid question occurrences, not file count.
6. Rank clusters separately within Reading, Listening, Speaking, and Writing.
7. Select clusters in rank order and complete their publication pass until each section reaches at least 80% publication-ready cumulative coverage.

### 6.3 Coverage definition

The platform distinguishes:

- **Planned coverage:** occurrences in clusters selected by the accepted Corpus-Derived Blueprint; this guides implementation order.
- **Publication-ready coverage:** occurrences in selected clusters whose materially distinct variants have reviewed, published canonical Assessment Items and resolved cluster-membership evidence; this controls MVP acceptance.

For a section, publication-ready cumulative coverage is:

```text
question occurrences belonging to publication-ready selected clusters
-----------------------------------------------------------------------
all discovered question occurrences in the section
```

Unresolved or low-confidence occurrences remain in the denominator. An occurrence without a reliable section assignment is a blocking snapshot finding and cannot be silently excluded from coverage. Coverage in one section cannot compensate for a shortfall in another section.

A cluster cannot be declared publication-ready merely by publishing one convenient member when reviewed membership evidence shows materially different original variants. Each such variant must either map to reviewed canonical content or remain an explicit unresolved occurrence outside the numerator.

Every occurrence has at most one primary cluster membership within a clustering version. The snapshot, clustering version, membership decisions, ranking, and coverage report must be reproducible.

### 6.4 Two-pass processing

Scope selection uses two different quality levels:

1. **Discovery pass:** broad, lower-cost extraction over the frozen corpus to support inventory, coarse item discovery, deduplication, clustering, and ranking. Discovery output cannot be published.
2. **Publication pass:** high-fidelity structuring, answer association, provenance capture, quality validation, agent enrichment, and human review for selected clusters.

The two-pass design prevents MVP selection from requiring publication-quality processing of every low-frequency item.

## 7. Content production workflow

### 7.1 Submission

An authorized editor creates a **Source Package** containing source assets and source metadata. The platform records the package owner, intended content scope, asset inventory, and immutable identity of each asset.

### 7.2 Structuring

The structuring workflow may use document parsing, OCR, speech recognition, layout analysis, media segmentation, and model-assisted interpretation. It produces a **Structured Draft**; it does not publish content.

The workflow must preserve uncertainty. Missing pages, incomplete answers, poor audio, duplicate material, conflicting answer keys, and ambiguous item boundaries must produce explicit quality findings rather than guessed canonical values.

### 7.3 Agent enrichment

For an approved item draft, the content-enrichment agent may propose:

- An explanation.
- A staged hint sequence.
- One or more teaching activities.
- Learning-objective assignments.

Every proposal identifies its source item version, model version, prompt version, and generation time. Generated material is a draft until reviewed.

### 7.4 Review and publication

Canonical item content and derived learning content have independent reviewable versions. Reviewers may approve, return, reject, withdraw, or supersede content within their publication authority.

The minimum publication lifecycle is:

```text
DRAFT -> READY_FOR_REVIEW -> PUBLISHED -> SUPERSEDED or WITHDRAWN
             |                    ^
             +----> RETURNED -----+
```

Publication is prohibited while required source evidence is absent or blocking quality findings remain unresolved.

## 8. Learning workflow

### 8.1 Session planning

The learning-planning agent creates a versioned **Learning Session Plan** from:

- Institution-visible published content.
- Learner goals and prior attempts.
- Current mastery estimates.
- Review-plan priorities.
- Instructor constraints, when present.

The plan identifies exact versions of assessment items and teaching content. It does not mutate those contents or directly change learner mastery.

### 8.2 Practice and attempts

The learner receives the appropriate text, image, audio, or video stimulus and submits the response declared by the item. A submitted **Attempt** is immutable.

### 8.3 Evaluation

Reading and Listening use deterministic answer evaluation when a validated answer key exists.

Speaking and Writing MVP provide formative feedback only. Feedback must:

- Use a versioned rubric.
- Identify observable evidence from the response or its transcript.
- Describe strengths and improvement areas.
- Provide actionable next steps.
- Avoid claiming an official or official-equivalent TOEFL score.

Re-evaluation creates a new **Evaluation**; it does not overwrite the previous evaluation.

### 8.4 Learner model and review

Evaluations update derived **Mastery Estimates** for relevant Learning Objectives and produce a **Review Plan**. The so-called wrong-question bank is a learner-specific projection from Attempts, Evaluations, mastery, and review scheduling; it is not a copied question library.

The next learning session consumes the updated learner state and closes the loop.

## 9. Functional requirements

### 9.1 Tenancy and access

- **TEN-001:** The platform must represent institutions, users, memberships, and role assignments separately.
- **TEN-002:** Every private content operation and learner-data operation must be authorized in an institution context.
- **TEN-003:** Platform public content and institution-private content must have distinct publication authorities.
- **TEN-004:** Searches, similarity queries, counts, exports, and errors must not leak another institution's private content.

### 9.2 Content and provenance

- **CON-001:** Raw source assets must be retained as immutable source records according to the established retention policy.
- **CON-002:** Every published item must link to exact source evidence.
- **CON-003:** The platform must preserve raw values and model outputs separately from reviewed canonical values.
- **CON-004:** Content changes must create new versions and retain publication history.
- **CON-005:** Missing, ambiguous, conflicting, duplicate, and degraded inputs must be represented explicitly.

### 9.3 Clustering and scope

- **CLU-001:** Raw asset duplicates must not inflate question frequency.
- **CLU-002:** Similar-question clustering must preserve original question occurrences and membership evidence.
- **CLU-003:** MVP cluster membership must be human-confirmed before the derived blueprint is accepted.
- **CLU-004:** Reading, Listening, Speaking, and Writing must each reach at least 80% publication-ready cumulative coverage in the accepted corpus snapshot.
- **CLU-005:** Scope reports must be reproducible from a snapshot, clustering version, and coverage policy.

### 9.4 Review and publication

- **REV-001:** All canonical and agent-generated MVP content must pass an explicit human review before publication.
- **REV-002:** The submitter may review their own submission, but submission and approval must be separately audited.
- **REV-003:** Institution Reviewers may publish only institution-private content.
- **REV-004:** Platform Reviewers publish public content and approve private-to-public promotion.
- **REV-005:** Later sampling policies are outside MVP and must be driven by measured quality and risk.

### 9.5 Learning and evaluation

- **LRN-001:** The platform must deliver playable and answerable items in all four sections.
- **LRN-002:** Every session must reference exact content versions.
- **LRN-003:** Every submitted attempt must remain immutable.
- **LRN-004:** Reading and Listening must support deterministic evaluation for validated items.
- **LRN-005:** Speaking and Writing must provide evidence-based formative feedback without an official score claim.
- **LRN-006:** Evaluations must update learning-objective mastery and review planning.
- **LRN-007:** A subsequent session must be able to use the updated learner state.

### 9.6 Agent behaviour

- **AGT-001:** Agents may only act through constrained, typed tools granted to their role.
- **AGT-002:** Agents must not publish content.
- **AGT-003:** Agents must not modify canonical source items, answer keys, or scoring specifications.
- **AGT-004:** Agent outputs must record the input content version, model version, prompt version, and supporting evidence.
- **AGT-005:** Agent uncertainty or tool failure must produce a reviewable failure state rather than fabricated completion.

## 10. Non-functional requirements

### 10.1 Auditability

The platform must reconstruct who submitted, generated, reviewed, published, withdrew, evaluated, or re-evaluated a record and which versions were involved.

### 10.2 Reproducibility

Corpus ranking, published content, learning sessions, and evaluations must be reproducible from their recorded inputs and versions, subject to the documented nondeterminism of model execution.

### 10.3 Idempotency and recovery

Retrying a submission or processing job must not silently duplicate canonical content. Long-running jobs must expose progress, failure, and retry state and must recover from workstation interruption.

### 10.4 Platform compatibility

Local structuring must run within the supported profiles:

- macOS on Apple M1 Max with 32 GB unified memory.
- Windows on NVIDIA RTX 4060 Ti with 16 GB VRAM.

Both profiles must produce the same versioned artifact contract and pass the same acceptance corpus, even when their internal model runtimes differ.

### 10.5 Data isolation and retention

Institution scope must be enforced at every persistence and retrieval path. Local workstations receive only task-required data and remove temporary material according to the established retention policy.

### 10.6 Observability

Operators must be able to observe job state, model and runtime versions, processing duration, resource failures, quality findings, publication state, and learner-evaluation failures without inspecting private content unnecessarily.

## 11. MVP acceptance gates

MVP is accepted only when every gate passes.

### Gate A: Corpus-derived scope

- A frozen corpus snapshot is identified by immutable version.
- Similar original questions are clustered with reviewable membership evidence.
- Raw duplicate assets do not inflate frequency.
- Planned and publication-ready coverage are reported separately.
- Each of the four sections reaches at least 80% publication-ready cumulative coverage.
- Unresolved occurrences remain visible and count in the denominator.
- An occurrence with unresolved section assignment blocks blueprint acceptance instead of being omitted.

### Gate B: Content production

- Every cluster counted toward publication-ready coverage completes the publication pass for its materially distinct original variants.
- Each published item retains exact source evidence.
- Missing, conflicting, duplicate, and degraded material produces explicit quality findings.
- Rerunning or retrying a processing job does not create duplicate canonical records.

### Gate C: Review and governance

- No unreviewed canonical or agent-generated content is visible to learners.
- An Institution Reviewer can publish private content without platform review.
- A private item cannot become public without Platform Reviewer approval.
- Self-review, when used, records separate submission and approval events.

### Gate D: Four-skill learning loop

- A learner can complete at least one accepted Reading, Listening, Speaking, and Writing activity.
- Reading and Listening produce deterministic evaluation.
- Speaking and Writing produce evidence-based formative feedback without official score claims.
- Evaluations update mastery and the review plan.
- A later learning plan selects content using the updated learner state.

### Gate E: Multi-tenant isolation

- Test Institutions A and B have private content and learner records.
- Neither institution can discover the other's private data through identifiers, lists, search, vector similarity, counts, media access, exports, or error messages.
- Public content remains accessible to both under platform policy.

### Gate F: Local structuring profiles

- The same accepted task contract runs on the supported Apple Silicon and NVIDIA profiles.
- Both profiles emit schema-valid artifacts with source evidence and version metadata.
- Worker interruption, lease expiry, retry, and result resubmission are handled without silent duplication.

### Gate G: Historical replay

- A completed learning session can identify the exact assessment-item, explanation, hint, teaching-activity, rubric, model, and prompt versions used.
- Re-evaluation retains both the original and new evaluation.
- Superseding or withdrawing content does not corrupt historical attempts.

## 12. Out of MVP scope

- Official or official-equivalent TOEFL score prediction.
- Automatic publication or sampling-based review.
- Rewriting canonical source questions or generating synthetic replacements as canonical items.
- Complete processing of the final 20% of low-frequency corpus occurrences.
- Running the structuring engine on learner devices or arbitrary administrator computers.
- Automatic sharing of institution-private content.
- Billing, subscription, marketplace, or revenue-sharing workflows.
- A guarantee that corpus frequency equals real examination probability.

## 13. Deferred implementation decisions

The following are intentionally not fixed by this Product Spec:

- Cloud provider and deployment region.
- Agent framework and cloud model provider.
- Local OCR, ASR, layout, vision-language, and embedding models.
- Queue, workflow engine, object-storage product, and application framework.
- Detailed database schema and external endpoint design.
- Post-MVP sampling thresholds and official-score calibration.

These decisions must preserve this Spec's product invariants and acceptance gates.

## 14. Change control

Implementation planning may sequence or narrow work within the accepted MVP, but it must not silently change product scope, content authority, coverage definition, human-review requirements, four-skill completeness, or evaluation claims. Changes to those decisions require a new Product Spec version.
