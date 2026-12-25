# Relationship traversal

A graph neighbourhood (a coaching lineage, an org chart, a supply chain) used to
be read one hop at a time: one relationship read per level, each waiting for the
one before it. `POST /api/ontology/relationships/traverse` walks it in one
request. The server expands one depth at a time with a single set-wise read per
depth, so the cost follows the depth of the walk and not the number of entities
it reaches.

## Request

```http
POST /api/ontology/relationships/traverse?project_id=<project>
Authorization: Bearer <token>
Content-Type: application/json
```

```json
{
  "start_entity_ids": ["8c5d4019-0000-4000-8000-000000000000"],
  "relationship_types": ["mentored", "coaches_team"],
  "direction": "both",
  "max_depth": 6,
  "max_edges": 2000,
  "entity_types": ["coach", "team"],
  "include_entities": true,
  "view": "summary"
}
```

| Field | Rule |
|---|---|
| `start_entity_ids` | 1 to 200 entities the walk starts from (depth 0). An id the caller cannot read is ignored, exactly as the relationship batch ignores it. |
| `relationship_types` | Required allowlist of 1 to 32 relationship types. Only relationships of these types are walked and returned. |
| `direction` | `out` follows a relationship from its source to its target, `in` from target to source, `both` either way. Default `out`. |
| `max_depth` | Hops from the start entities, 1 to 8. Default 3. |
| `max_edges` | Most edges returned, 1 to 5,000. The server cap applies whatever the request asks. Default 1,000. |
| `entity_types` | Optional. Every entity on the walk, the start entities included, must be of one of these types, and an edge is returned only when both its ends are. Use it to walk through an intermediate type (a coach to a team to a coach) while dropping every other type. |
| `include_entities` | Return the id, type and name of every entity reached. Default `true`. |
| `view` | `summary` (default) omits edge properties and evidence, as in the relationship batch. `full` returns the batch's full edge row. |
| `valid_at`, `valid_from` + `valid_to` | The same valid-time filters as the relationship reads. |

## Response

```json
{
  "start_entity_ids": ["8c5d4019-0000-4000-8000-000000000000"],
  "edges": [
    {
      "id": "5f1c8d81-0000-4000-8000-000000000000",
      "relationship_type": "mentored",
      "valid_from": null,
      "valid_to": null,
      "from_entity_id": "8c5d4019-0000-4000-8000-000000000000",
      "to_entity_id": "e5eea6d0-0000-4000-8000-000000000000",
      "from_entity": {"id": "8c5d4019-0000-4000-8000-000000000000", "name": "Ada", "entity_type": "coach"},
      "to_entity": {"id": "e5eea6d0-0000-4000-8000-000000000000", "name": "Bo", "entity_type": "coach"},
      "depth": 1
    }
  ],
  "entities": [
    {"id": "8c5d4019-0000-4000-8000-000000000000", "entity_type": "coach", "canonical_name": "Ada", "depth": 0},
    {"id": "e5eea6d0-0000-4000-8000-000000000000", "entity_type": "coach", "canonical_name": "Bo", "depth": 1}
  ],
  "depth_reached": 1,
  "truncated": false,
  "truncated_reason": null
}
```

- `edges` use the relationship batch's edge shape and add `depth`, the hop that
  found the edge (1 for a relationship of a start entity). Each relationship
  appears once however many paths reach it, in the order the walk found it:
  by depth, then most recently updated, then id.
- `entities` lists every entity reached, start entities first, with the hop that
  first reached it. It is empty when `include_entities` is `false`.
- `depth_reached` is the deepest hop that returned an edge, 0 when none.
- A cycle is walked once: an entity is expanded the first time it is reached,
  and the edge that closes the cycle is returned once.

## Bounds are reported, never silent

`truncated` is `true` when a bound stopped the walk with more to read, and
`truncated_reason` says which:

| Reason | Meaning | What to do |
|---|---|---|
| `max_edges` | The edge cap cut the walk short. The edges returned are the first `max_edges` in the order above, the same on every run at the same data version. | Raise `max_edges` (up to 5,000), narrow `relationship_types` or `entity_types`, or start from fewer entities. |
| `max_depth` | The last hop returned edges and at least one more relationship leads on from it. | Raise `max_depth` (up to 8). |

A walk that ends because nothing leads on is complete: `truncated` is `false`.

## What a caller sees

The traversal applies the checks the relationship reads apply, to every edge and
to both of its endpoints, inside the read for each depth and before any cap:

- project and tenant, the selected project branch (`X-Lodge-Branch-Id`), and
  accepted review state;
- subject scope, entity markings and entity object policy on each endpoint;
- relationship markings and relationship object policy on each edge;
- the start entities pass the same visibility, marking and object-policy gate
  as the relationship batch's requested entities.

An edge with an endpoint the caller cannot see is never returned, and neither
is anything reachable only through it. It does not fill `max_edges` and cannot
set `truncated`, so neither the cap nor the flag reveals that it exists. A
relationship that object policy would only redact elsewhere is omitted rather
than returned as a redacted row. Every entity returned is checked against the
entity read model once more before the response is built.

Export controls and the audit trail apply as for any relationship read: the
read is recorded as a relationship disclosure, and policy and marking decisions
are audited.

## Caching

A repeated traversal is answered from stored bytes, in tens of milliseconds, when
the response cannot differ between callers: the project has no entity or
relationship object policy, no entity or relationship marking and no subject
scope that could apply. The bytes are valid only until a relationship, bundled
tabular relationship, mapping or any other entity input of the project changes.
Cached responses add an `ETag` and `Cache-Control: private, no-cache`.

## SDKs

```ts
const walk = await ontology.traverseRelationships([coachId], {
  relationshipTypes: ["mentored"],
  direction: "both",
  maxDepth: 6,
});
```

```python
walk = client.ontology(project_id).traverse_relationships(
    [coach_id], relationship_types=["mentored"], direction="both", max_depth=6
)
```

Apps in App Workspace import `traverseRelationships` from `@lodge/sdk`. The
generated clients expose the operation as `traverse_relationships`. The
operation requires the `read:entities` scope.
