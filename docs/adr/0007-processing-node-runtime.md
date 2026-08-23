---
status: accepted
---

# Package Processing Nodes as a separate contract-driven Python distribution

## Context

Apple Silicon and NVIDIA workers may require different acceleration runtimes, but they must pull the same constrained jobs and emit the same versioned artifacts. Phase F must establish the deployment and contract seam without choosing perception models prematurely.

## Decision

- Package the Processing Node as a Python 3.14 distribution separate from the cloud application.
- Keep the coordinator platform-neutral and load only registered task-handler adapters.
- Maintain hardware-profile lock inputs separately when model handlers are introduced: Apple Silicon adapters are selected in Slice 2 by M1 Max evidence, and NVIDIA adapters are selected in Slice 8 by RTX 4060 Ti evidence.
- Require outbound-only operation and the same machine-readable task, error, quality, and artifact schemas on both profiles.
- Ship no model, arbitrary command handler, or inbound control server in Phase F.

## Consequences

Phase F can verify deployable separation and schema compatibility without claiming model-runtime parity. Exact OCR, ASR, layout, embedding, and vision-language runtimes remain blocked on the benchmarks and acceptance corpora assigned to later Slices.

