# Slice 2 Development Baseline

This document records the Processing Node contract and one real, read-only Reading structuring path exercised for Gate S2. It is evidence for Slice 2 only; it does not claim corpus support, canonical correctness before review, four-skill completion, production deployment, or MVP acceptance.

## Verified command surface

Slice 2 extends the verified workspace with one aggregate Gate command:

```sh
UV_CACHE_DIR=.local/uv-cache uv run --frozen python tools/run_slice2_gate.py
```

The local ignored file `.local/slice2-real-sample.json` authorizes one source path and exact SHA-256 digest. The Gate rebuilds the Apple-native helper, runs the full workspace check, runs the targeted Slice 2 runtime and failure matrix, executes the same real-sample UAT request twice, and reruns Gate S1. Native Vision execution requires Apple Silicon macOS and access to the operating-system Vision service. A managed execution sandbox that denies that service can surface the framework's opaque `nilError`; such a run is an environment failure and is not an acceptable Gate context.

## Accepted Slice 2 behavior

The controlled path proves:

- Strict versioned Processing Node capability, structuring-job, task-access, attempt, lease, result-manifest, cleanup, evidence, finding, progress, and failure contracts without arbitrary command execution or persisted credentials.
- Authenticated outbound node registration and pull, capability matching, fixed leases, heartbeat progress, compare-and-swap state transitions, lease expiry, retry, cancellation, exact duplicate result acceptance, and Institution-scoped non-disclosing reads.
- Exact task-scoped source reads, source-digest verification, locally registered handler dispatch, non-sensitive recovery state, cleanup before completion, two-phase artifact staging, and atomic final publication.
- An Apple PDFKit/Vision adapter selected by measured evidence. Embedded PDF text is used only when a page reaches the documented threshold; otherwise accurate Vision OCR produces explicit top-left point coordinates and review overlays.
- Conversion of a complete result into an institution-private, unpublished Structured Draft with the full result manifest binding, separate raw source references and model output, exact Source Evidence, and explicit ambiguity, missing-key, duplicate-page, unsupported-structure, and degraded-processing findings.
- No implicit model-to-canonical conversion. Human-supplied canonical content enters the existing Slice 1 lifecycle only through a separate audited action; open blocking findings prevent publication.
- The reviewed path reuses the existing submit, approve, publish, practice, deterministic evaluation, and learner-state interfaces.

## Real Reading evidence

The authorized fixture is `sample_data/新托福26年1月至5月真题/1.21新托福真题第一套/真题-1-阅读.pdf` with SHA-256 `0f1ec41648f1d5d67c294fd62afc202c9931366a0514d45a1ae2b893949c8984`. The source remains read-only; the Gate rejects any size, modification-time, or digest change.

The accepted adapter benchmark processed all 23 pages with Vision OCR because PDFKit exposed only 437 embedded characters in total and no page reached the 200-character threshold. It produced 692 reviewable observations, 28,875 recognized characters, mean confidence `0.9851156`, measured latency `10,288 ms`, and peak resident memory `623,591,424` bytes on macOS build `25F84`, PDFKit `1.0`, and Vision request revision `3`. These measurements select one adapter for this fixture and hardware profile only.

Ignored UAT evidence contains the source inventory and hashes, cloud job and attempt history, result manifest, native/OCR metrics, exact Source Evidence, page-image overlay bundle, processing draft, Content Library Structured Draft, quality findings, cleanup evidence, and per-file hashes. A failed or partial UAT directory is never renamed to the complete run path.

## Failure and recovery evidence

The targeted matrix covers worker interruption and lease expiry, restart resubmission after result-transport failure, exact duplicate results, changed source hashes, expired task access, missing evidence, invalid coordinate spaces, unregistered handlers, partial artifact staging, and cleanup failure. Cleanup failure blocks further work until recovery succeeds. A partial upload cannot submit a complete result, and changed result identities or payloads conflict instead of silently duplicating work.

The same deterministic synthetic handler request produces stable artifact bytes under fixed inputs and versions. The real native adapter records runtime and model revisions in every result; repeatability claims do not extend across undocumented operating-system or Vision revisions.

## Gate acceptance and deferred work

Gate S2 passes only after the aggregate checks, targeted matrix, native build, real leased-job UAT, exact idempotent UAT rerun, and Gate S1 regression all pass. The ignored final Gate manifest and UAT digest are reported in the implementation handoff.

Slice 2 does not inventory the corpus, cluster repeated questions, infer missing answer keys, publish the real draft, add NVIDIA execution, add vector retrieval or agents, or claim publication-ready coverage. Those remain separately authorized later Slices.
