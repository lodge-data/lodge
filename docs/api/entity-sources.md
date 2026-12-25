# Entity sources

Entity source links connect an already-resolved ontology entity to a durable
Lodge asset without copying the source into entity properties. A link records
the source asset kind and ID, an optional exact locator, the active project
branch, and the attributed lineage emitter.

Use `POST /api/ontology/entity-sources/attach?project_id=<uuid>` to attach up to
1,000 source units in one request. Documents may be linked as a whole or by a
validated document locator. DataTable sources should use `row_key`, `row_ids`,
`row_range`, or `identity` so the link remains stable and auditable.

Use `POST /api/ontology/entity-sources/extract?project_id=<uuid>` with the
returned source-link IDs to enqueue evidence-backed fact extraction. The
worker anchors identity to the linked entity, rejects facts whose quoted
evidence is absent from the source, records exact property provenance, and
persists progress and failures on a cancellable ingestion job. Only Document
and DataTable source units are accepted, so every persisted link
has a complete extraction and profile-display path.

Use `GET /api/ontology/entity-sources?project_id=<uuid>&entity_id=<uuid>` to
list links in the active branch. Entity profile responses also include attached
sources alongside sources inherited from prior ontology extraction.

All routes require project access and centralized project-policy checks.
Mutation requests require editor role and are audit-attributed to the caller.
The `X-Lodge-Branch-Id` header selects the project branch; source links
and queued extraction jobs never cross branch boundaries.
