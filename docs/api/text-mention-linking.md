# Text-mention linking

The feeds that make up "what is going on" — headlines, advisories — arrive
with no edges. A headline that says *China warns Iran over the Strait of
Hormuz* names three entities the ontology already has, and until it is linked
to them nothing downstream (the entity brief, counts per country per day,
alerts) can read it as being about them.

Text-mention linking is a deterministic inference mode on a **relationship
type**: every entity of the type's `from_entity_type` whose one text property
contains the name (or an alias) of an entity of the `to_entity_type` gets one
edge of that type. No model is involved.

## Declare it

```http
PATCH /api/admin/ontology/relationship-types/{id}
{
  "inference_enabled": true,
  "inference_policy": {"mode": "text_mention", "text_property": "headline"}
}
```

| Field | Meaning |
| --- | --- |
| `mode` | `agent` (default; the model-backed projector over source evidence), `text_mention`, or `spatial_proximity` (see [spatial-proximity linking](spatial-proximity-linking.md)). |
| `text_property` | Required for `text_mention`: the source type's property whose text is searched. |
| `minimum_name_length` | Names shorter than this are never searched for. Default 4, so "Oil" in a headline is not a mention of the commodity. Range 2–64. |

A `text_mention` type is never offered to the agent projector, and an
`agent` type is never linked by name.

## How it matches

Whole words, case-insensitive, longest name first — "Strait of Hormuz" wins
over "Hormuz". Canonical names and aliases both count. A name two live
entities share resolves to neither: a match that could mean either is not a
mention of one of them.

## When it runs

A scheduled task (`text_mention_linking_5m`, every five minutes by default)
walks every project with an enabled `text_mention` type and links the
sources that claim an instant inside the lookback (48 hours; the instant is
`valid_from`, the column the source type's time binding fills, falling back
to when a sync last touched the row). At most 5,000 sources per type per
pass. Edges that already exist are skipped, so a missed tick costs nothing
and a double tick writes nothing twice.

Settings: `scheduled_text_mention_linking_enabled`,
`scheduled_text_mention_linking_cron`, `scheduled_text_mention_lookback_hours`,
`scheduled_text_mention_pass_limit`.

A backfill over history is the same function with no lower bound:

```python
from backend.modules.ontology.mentions.text_mention import link_project_text_mentions
link_project_text_mentions(session, project_id=..., tenant_id=..., since=None, limit=50_000)
```

## What an edge carries

Each pass is one projection run whose source is the relationship type
itself. Every edge has `projector_id` and `write_scope`
`text_mention:<relationship type>`, confidence 0.9, `valid_from` equal to the
source entity's own `valid_from` (a mention happened when the headline was
published), and properties `{"match": "<the name that hit>", "text_property":
"headline"}`.

## What reads it

The [entity brief](entity-brief.md) treats mention edges as **signals**, not
activity: for an entity that is the target of a declared `text_mention` type,
"what names it" comes from these edges (`signal_source: "text_mention"`,
with `signal_total` for the whole window) instead of the brief's own name
scan, and a busy news week never reads as thirty active threats.
