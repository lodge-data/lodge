# Identifier resolution

Records outside the ontology name an entity by a source identifier: a team id
in a stats feed, an account id in a CRM export. Identity resolution can later
merge the entity that carried that identifier into a survivor. The survivor
keeps one value per identifier property, so a record that still carries the old
id matches no entity by property filter, even though the platform still knows
the id belonged to the survivor.

`POST /api/ontology/identifiers/resolve` answers "which entity does this
identifier name today", following merges.

## Request

```http
POST /api/ontology/identifiers/resolve?project_id=<project>
Authorization: Bearer <token>
Content-Type: application/json
```

```json
{
  "namespace": "court_metrics_team_id",
  "values": ["103361", 103360, "999999"],
  "entity_type": "team"
}
```

| Field | Rule |
|---|---|
| `namespace` | The identifier namespace recorded on the entities' identifier claims. Known aliases are accepted. An unusable name is `422`. |
| `values` | 1 to 1,000 values, each 1 to 512 characters. JSON numbers are accepted and read as their decimal text. |
| `entity_type` | Optional. Report only entities of this type. Omit to match any type. |

Each value is normalized the way claims are stored: trimmed, lower-cased and
whitespace-collapsed for an ordinary namespace, and in canonical form for
namespaces such as DOI, ORCID and URL. The built-in `phone` namespace (aliases
include `phone_number`, `mobile` and `cell`) stores E.164 form: extensions are
dropped, a 10-digit or 1-prefixed 11-digit number gains `+1`, and a number
written with `+` keeps its country code, so `(608) 555-0101` and
`+16085550101` match. A phone value with fewer than 7 or more than 15 digits
is rejected.
The response echoes both the submitted and the normalized value.

## Response

```json
{
  "namespace": "court_metrics_team_id",
  "entity_type": "team",
  "items": [
    {
      "value": "103361",
      "normalized_value": "103361",
      "status": "resolved",
      "reason": null,
      "matches": [{
        "entity_id": "8c5d4019-0000-4000-8000-000000000000",
        "entity_type": "team",
        "canonical_name": "Bob Jones University men basketball",
        "matched_via": "merged_member",
        "merged_member_ids": ["5f1c8d81-0000-4000-8000-000000000000", "e5eea6d0-0000-4000-8000-000000000000"]
      }]
    },
    {
      "value": "999999",
      "normalized_value": "999999",
      "status": "unresolved",
      "reason": "no_live_match",
      "matches": []
    }
  ]
}
```

`items` has one entry per submitted value, in request order. Nothing is
dropped, and a repeated value keeps its own slot.

| `status` | Meaning |
|---|---|
| `resolved` | Exactly one visible entity answers to the value. |
| `ambiguous` | Several visible entities answer to it. All are in `matches`; the platform never picks one. |
| `unresolved` | Nothing visible answers to it. `reason` is `no_live_match` (nobody claimed it, every claim is revoked, or the answering entity is not visible to the caller) or `invalid_value` (the namespace rejects the value). |

A match reports how the value reached the entity:

- `direct`: the entity itself carries the identifier. `merged_member_ids` still
  lists merged members that carry the same value.
- `merged_member`: only an entity merged into this one carried it. The merged
  entities that carry the value are in `merged_member_ids`.

`entity_id` is always the entity that is live now, so it can be used directly
with `/ontology/entities/batch` and every other entity read.

## What it reads

The answer comes from the project's identifier claims, the ledger of every
identifier each entity has carried, together with the merges of the active
graph revision.

- Revoked claims and claims marked invalid are ignored.
- Merges are followed through the active revision of the selected branch, and
  through chained merges (A into B, then B into C) to the final survivor.
- An entity that is its own survivor in the revision resolves to itself.
- With a branch selected (`X-Lodge-Branch-Id`, or the SDK's `projectBranchId`),
  claims written on that branch resolve inside it and nowhere else, and an
  entity the branch has edited resolves to the branch's copy.
- Only claims are consulted. A property value that was never recorded as a
  claim in the namespace does not resolve, and the endpoint does not scan
  entity properties. Source-defined identifier mappings write the claims; check
  that the namespace has claims for the entity type before relying on it.

## Authorization

The same rules as entity reads apply, and a hidden entity is
indistinguishable from an identifier nobody claimed:

- the caller needs the project's `ontology.data.read` capability (`read:entities`
  for an API key), and the project's content export controls apply;
- each surviving entity passes the visibility check used by entity lists:
  revision membership, branch overlay, subject scope, markings, and object
  policy. An entity the caller cannot see is reported `unresolved` with reason
  `no_live_match`, and its id, name and type are never returned;
- policy and marking decisions are audited, and every call is recorded as an
  entity content disclosure.

## Bounds

A request carries at most 1,000 values and may read at most 20,000 matching
claims. A namespace so dense that the values match more claims than that is
refused with `422`; it is never answered with a truncated result.

## Using it

An app that holds records keyed by a source id resolves the distinct ids once,
then joins on the returned `entity_id`:

```ts
const ids = [...new Set(playerSeasons.map((row) => row.teamId))];
const { items } = await ontology.resolveIdentifiers("court_metrics_team_id", ids, {
  entityType: "team",
});
const programByTeamId = new Map(
  items
    .filter((item) => item.status === "resolved")
    .map((item) => [item.value, item.matches[0].entityId]),
);
// 103361 now maps to Bob Jones University men basketball, the survivor of the
// merge that retired the entity carrying 103361.
```

Handle `ambiguous` and `unresolved` explicitly; do not default them to a guess.

The same call is available as `resolveIdentifiers` in `@lodge/sdk` (App
Workspace) and `client.ontology(projectId)`, `resolve_identifiers` in the
Python SDK, `resolve_identifiers` in the generated clients
(`lodge_api_client.api.ontology.resolve_identifiers`, `OntologyApi.resolveIdentifiers`),
and as the raw route above.
