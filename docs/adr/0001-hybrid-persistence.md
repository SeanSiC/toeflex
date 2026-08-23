---
status: accepted
---

# Use hybrid persistence with a relational source of truth

TOEFLex will use relational storage as the source of truth for versioned business records and authorization, object storage for large source and media artifacts, and a rebuildable vector index for clustering, semantic retrieval, and recommendation recall. A vector database alone cannot preserve transactional relationships, publication authority, audit history, and exact historical versions; relational storage alone would make large-media handling and semantic retrieval unnecessarily weak.

## Consequences

Canonical existence, ownership, and authorization are always resolved from relational records. Vector entries must carry canonical version and content scope, can never be the only copy of a fact, and must be rebuildable. Object lifecycles are owned by canonical records. MVP should prefer relational vector capability and introduce a separate vector store only after measured need.
