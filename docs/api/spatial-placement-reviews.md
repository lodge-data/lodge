# Spatial placement reviews

Spatial frame transforms are immutable source claims. Engineering review does
not rewrite a transform or its projection provenance. It appends a separate
decision that the spatial resolver uses as the transform's effective review
state.

## Submit a review

`POST /api/network/site-models/{model_id}/frame-transforms/{transform_id}/reviews`
requires `ontology.data.write` for the model's exact project branch. The child
and parent frame entities must both remain visible to the caller.

```json
{
  "request_id": "cccccccc-0000-4000-8000-000000000019",
  "decision": "request_revision",
  "rationale": "A surveyed mount transform and calibration report are required.",
  "evidence": [
    {
      "kind": "measurement",
      "summary": "Only nominal vendor dimensions and an approximate pose are available.",
      "locator": {"fields": ["dimensions_m", "position_m"]}
    }
  ]
}
```

Each evidence item must identify at least one `asset_id`, `source_uri`, or
structured `locator`. Supported kinds are `file`, `document`, `measurement`,
`operation_run`, and `external_reference`.

Decisions have these effects:

| Decision | Effective status | Resolver behavior |
|---|---|---|
| `accept` | `accepted` | Eligible and ranked as reviewed evidence |
| `request_revision` | `proposed` | Eligible, but visibly provisional and below accepted evidence |
| `reject` | `rejected` | Excluded from the active frame graph |

`request_id` makes retries idempotent for one transform. Repeating the same
request returns the existing review with `created: false`. Reusing the ID with
different content returns `409 Conflict` and never changes the first decision.

## Read review history

`GET /api/network/site-models/{model_id}/frame-transforms/{transform_id}/reviews`
requires `ontology.data.read` and returns review history newest first. Use
`limit` (1–100), `offset`, `has_more`, and `next_offset` to retrieve every page
without truncation. The current placement response also includes the latest review as
`placement_review`; its `assurance.placement_review_status` is the effective
state used by the resolver.

World snapshots remain frozen evidence. A review changes subsequent live
resolution and future snapshots; it does not reinterpret a previously captured
snapshot.
