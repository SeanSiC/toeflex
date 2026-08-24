# Repository Guidelines

## Documentation Authority

Read the relevant documents completely before planning or implementation:

1. `TOEFLEX_PRODUCT_SPEC_v0.1.md` — product scope, business rules, and MVP acceptance source of truth.
2. `CONTEXT.md` — canonical domain language; keep it free of implementation details.
3. `TOEFLEX_SYSTEM_ARCHITECTURE_v0.1.md` — module ownership, deployment shape, data placement, and architectural invariants.
4. `docs/adr/` — accepted hard-to-reverse decisions.
5. `TOEFLEX_IMPLEMENTATION_PLAN_v0.1.md` — execution order, dependencies, deliverables, tests, Gates, and stop conditions.

On conflict, the Product Spec wins. Correct the Plan or implementation; do not silently reinterpret the Spec. A material product change requires a new Spec version.

## Current Repository State

Phase F, Slice 1, and Slice 2 are implemented and verified through Gate S2. The repository now includes the locked Foundation workspace, the controlled institution-private Reading loop, relational Slice 1 persistence, deterministic evaluation and learner-state feedback, durable audit metadata, the versioned Processing Node contract and orchestration lifecycle, the outbound Apple Silicon Reading structuring path, review-only result ingestion, controlled atomic UAT, and the Gate S2 runner. The next possible milestone is Slice 3, but it remains separately authorized work and must not begin merely because Gate S2 passed.

The verified command surface is documented in `docs/development/development-baseline.md`, `docs/development/slice1-baseline.md`, and `docs/development/slice2-baseline.md`. The aggregate command is `uv run python tools/dev.py check`; the Gate commands are `uv run python tools/run_foundation_gate.py`, `uv run python tools/run_slice1_gate.py`, and `uv run --frozen python tools/run_slice2_gate.py`. Do not present commands for later Slices as current tooling.

`sample_data/` contains approximately 65 GB of authorized real source material. Treat it as read-only. Never move, delete, rewrite, unpack into, stage, commit, or publish it. Keep `.DS_Store`, downloaded models, credentials, local databases, caches, learner media, transcripts, and UAT output untracked. Use small synthetic or explicitly sanitized committed fixtures; keep real-sample UAT output ignored and observable through manifests.

## Core Product Invariants

- Preserve raw source assets, model output, reviewed canonical values, and derived indexes separately.
- Every published Assessment Item must retain exact Source Evidence.
- Human review is mandatory for all canonical and agent-generated MVP content. The same User may submit and approve, but those remain separate audited actions.
- Platform Reviewers publish Public Content and private-to-public promotions. Institution Reviewers publish their Institution's Private Content.
- Agents may propose Explanations, Hint Sequences, Teaching Activities, Learning Objective assignments, and Learning Session Plans. They must not modify canonical content, approve reviews, or publish.
- Speaking and Writing provide Formative Evaluation only; never claim an official or official-equivalent TOEFL score.
- Institution-private data must not leak through identifiers, lists, search, vector similarity, counts, media access, exports, caches, logs, or errors.
- Relational storage is the source of truth. Object storage holds large artifacts; vector indexes are rebuildable projections.
- Reading, Listening, Speaking, and Writing must each reach at least 80% publication-ready cumulative coverage. Planned coverage alone does not satisfy MVP acceptance.
- The cloud control plane remains a modular monolith for MVP. Fixed Processing Nodes pull typed jobs over outbound connections and cannot publish content or change authorization.
- Apple Silicon and NVIDIA runtimes may differ internally but must satisfy the same versioned task and artifact contracts.

## Implementation Method

- Execute one Plan Phase or Slice at a time and stop at its Gate.
- Do not begin dependent work while a prerequisite Gate is open or failed.
- Prefer the narrowest runnable vertical slice with observable artifacts and UAT.
- Test through module interfaces. Keep storage, vendor, model, and transport details behind adapters at real seams.
- Preserve uncertainty as structured findings; never guess missing answers, source evidence, section assignment, or publication readiness.
- Bind every run to schema versions, source digests, content versions, model and prompt versions where applicable, and artifact hashes.
- Publish run artifacts atomically. A failed or partial run must not appear complete.
- Before count or hash Gates, reject unexpected files such as `.DS_Store`.
- Use the codebase knowledge graph for code discovery when code exists: `search_graph`, then `trace_path`, then `get_code_snippet`; use `rg` for documentation, configuration, literals, and graph-insufficient searches.

## Testing and Verification

Phase F established the exact cross-platform command surface recorded in `docs/development/development-baseline.md`. Every later Slice must extend and run its documented formatting, linting, static-analysis, deterministic-test, contract, integration, isolation, migration, and UAT checks.

Verification must cover observable outcomes, rejection paths, idempotent retry, historical replay, two-Institution isolation, and atomic artifacts. Real-sample UAT must not mutate source material. Final acceptance requires Product Spec Gates A through G and the architecture acceptance conditions.

## Working Method and Authorization Boundaries

Development uses one Main Agent and up to five concurrently running Worker subagents by default; the Main Agent does not count toward the five-Worker limit.

- Use GPT-5.6 Sol as the Main Agent. It owns requirement interpretation, solution design, task decomposition, scope control, business-rule interpretation, change review, risk handling, verification review, final decisions, and acceptance.
- The Main Agent uses an `auto` delegation policy. Based on whether work can be separated into independent, non-overlapping tasks under the single-writer rule, it may use no Worker or delegate to one through five Workers and may run them serially or in parallel without requesting approval for each delegation. `auto` applies only to the delegation decision; it does not change the Main Agent's model, reasoning effort, authority, or responsibilities.
- `luna_worker` is the only permitted subagent route. Every Worker must be invoked by that name and must use GPT-5.6 Luna with `model_reasoning_effort = "max"`. Do not substitute the built-in `default`, `worker`, or `explorer` roles, another custom Agent, another model, or another reasoning tier.
- Delegate only concrete implementation tasks that are narrow, clearly bounded, independently completable, and expressible as a one-sentence objective. Suitable work includes scoped code changes, defect fixes, targeted checks, and implementation details.
- The Main Agent may delegate zero or more such tasks over the life of a request, but no more than five `luna_worker` instances may run concurrently, their scopes must not overlap, and delegation must not expand the user's requested outcome.

Before delegation, the Main Agent must define a task contract containing:

- A one-sentence objective and expected result.
- The files, modules, and data the Worker may access or modify.
- Inputs, Product Spec requirements, architecture constraints, business rules, and acceptance standards that must remain unchanged.
- Prohibited actions, excluded adjacent work, and content that must remain untouched.
- Exact validation commands, observable evidence, and acceptance criteria.
- Stop conditions and the result format to return to the Main Agent.

`luna_worker` must not modify the overall goal, business rules, or acceptance criteria; broaden its scope; change unrelated content; obtain new authority; or start another subagent. If it encounters ambiguity, conflicting rules, missing authority, an out-of-scope dependency, or overlapping ownership, it must stop and return the evidence and required decision to the Main Agent.

The shared workspace follows a single-writer rule: the Main Agent and Workers must not edit overlapping files concurrently. Every file or module must have one active writer, and no Agent may revert another Agent's changes. The Main Agent owns integration and must inspect the actual final diff, review the Worker's evidence, and rerun or independently check risk-critical tests before accepting the result. A Worker's statement that work is complete is not sufficient evidence of completion.

`luna_worker` is explicitly allowed to use only GPT-5.6 Luna at `max` reasoning effort; `xhigh`, `ultra`, and high-speed tiers remain prohibited. If the current execution entry point cannot invoke `luna_worker` by name or cannot guarantee GPT-5.6 Luna at `max`, do not silently substitute another route or configuration. Report the limitation and wait for the user's decision.

Stay focused on the user's current request. Do not expand a review or diagnosis into implementation, refactoring, committing, pushing, pull-request creation, deployment, publishing, or writes to external systems. Permission-sensitive, destructive, publishing, and external-write decisions belong to the Main Agent, which must verify that the user has authorized the action and request authorization when needed.

Unless the user explicitly requests it, do not run `git commit`, `git push`, create a pull request, deploy, or publish. Planning or implementation authorization alone does not authorize those operations, creating paid resources, changing credentials, weakening safeguards, or unrelated external writes.

Preserve existing user and Codex configuration; do not overwrite or delete unrelated settings. If completion would require changing an accepted business rule, Product Spec, or acceptance standard, stop implementation and present the evidence, impact, and required decision to the user. Also stop for missing external authority, destructive action, unreconciled remote history, or expansion beyond the active Phase or Slice.
