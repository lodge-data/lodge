# Entity brief

One read that answers what an operator asks when they click a mark: what does
this entity touch, what is going on around it right now, and how worried
should I be. It is computed from the ontology alone — the entity's
relationships and the time bindings its neighbours' types declare — and it is
screened by the same policies as the entity detail read.

```http
GET /api/network/entity/{entity_id}/brief?project_id=...&score_property=cii_score&signal_days=7
Authorization: Bearer <token>
```

The caller needs the project's `ontology.data.read` capability and content
read access. The subject entity passes the marking and subject-scope gates;
neighbours come from the policy-aware relationship window; every entity whose
properties the brief reads goes through object/property policy and marking
redaction. Policy decisions are audited under `network.entity_brief`.

### Completed refreshes

A type's persisted `summary_card.brief` also declares the context to prepare
before anyone clicks an entity. The `entity_brief_refresh` background job builds
complete cards, including nearby activity, in read-only repeatable-read source
views. Shared entity and governance inputs remain bound to that view, caller,
tenant, branch and public-disclosure scope. Large sets use complete per-card
reads.
Canonical relationship windows and active candidate geometries are shared
within each bounded batch of up to 50 cards; every card retains its own counts
and context. Identical signal searches share their source read while preserving
each card’s own exclusion. History ownership and empty histories are checked
once per batch.
The pending scan selects bounded identities and timestamps without sorting the
entire backlog, then loads that batch's complete entity fields and previous
cards. Published cards leave the pending set for the current pass.
Long ASCII signal names use up to 32 literal characters starting at an indexable
word for the index lookup; the full canonical-name match,
original pattern attribution, branch scope and candidate limit still decide
which signals are returned.
Non-ASCII names retain the complete lookup pattern so locale-sensitive case
matching keeps the same context.
Each batch publishes its cards and required read audit together. A failed or
cancelled batch leaves the previous completed cards available. The execution
has persisted progress and the normal asset-graph cancellation control.

When the query matches that declaration, `completed_refresh: true` identifies a
prepared response. `as_of` is its data-read timestamp, shown on the card. It is
the latest completed context, rather than a calculation at click time. Its
`trend` is read with each response, because the hourly scorer writes score
history without changing anything else the card reads. There is one stored card
per entity and branch; a changed declaration replaces it. Large projects can
require several passes; cards without a completed response use the live
calculation.

A card is rebuilt only when what it shows can have changed. Each card records
the project's data version when it was built (every committed write to an
entity, property, relationship or type moves it, as does any change to the
project's relationship type definitions), and the earliest instant one of its
time windows turns over: an activity beside it or in its second ring ending or
ageing out of "active", a linked or name-scanned signal leaving the signal
window, or any active record within the nearby radius, listed or only counted,
ending. A card whose project version moved or whose instant passed is stale,
and a stale card is rebuilt at most once an hour, so a project that writes
continuously rebuilds each card hourly and a project that writes nothing
rebuilds only what lapses. The minute read-cache scheduler continues bounded
preparation passes and checks each finished project for stale cards every ten
minutes; a check that finds none builds nothing. One pass uses one check
instant, so a card built during the pass is not revisited by it.
A partial pass that publishes cards queues its continuation and wakes the worker
after closeout commits; it does not wait for the periodic scheduler.
Successful passes do not spend the next pass's retry budget; a failed pass
keeps the normal retry backoff.
A pass that yields without publishing cards queues a worker retry after one
minute. Its persisted retry time prevents an earlier drain from starting it.
Cancellation prevents continuation, including delayed retries.
Preparation yields between batches when the host is busy or priority ingestion
work is waiting, retaining completed cards for the next pass.
Name-scanned signals match canonical names, with the selected branch applied
before the candidate limit. Aliases do not turn unrelated headlines into
signals. Renames and archiving use the maintained project search index.
Equal-time candidates have a stable identity order.

New entities and changed card declarations request preparation on the next
minute tick, even when the last completed refresh is recent. A cancelled run
keeps its normal scheduling pause.

`summary_card.brief.record_scores: false` prepares full cards without also
requesting a separate score-history pass. Existing declarations retain their
score recording by default. This keeps a display declaration from introducing
another per-entity calculation when history is not requested.

Authorization remains current: project capability, export controls, subject
entity and publication checks still run. Every prepared read also checks the
policy-owned caller-invariance proof across all types and relationships. Any
object/property policy, marking, subject restriction or unavailable version
guard refuses shared context and uses the governed live read. Tenant, project,
branch and normalized query parameters separate stored responses. Disabling
`read_cache_enabled` also restores live reads and stops preparation.

| Query | Meaning |
| --- | --- |
| `project_id` | Required. |
| `score_property` | Optional. A numeric property read off the entity and its neighbours for the score's `linked_score` part — the deployment's own instability index, for example. |
| `signal_days` | How far back signals are read. Default 7, at most 90. |
| `glance_properties` | Optional, comma-separated, at most eight. Numeric properties each connected entity is returned with (`entities[].glance`), so a chokepoint's commodities can read "Copper +4.9" and a country's neighbours their instability index. Non-numbers are left out. |

## Response

```json
{
  "id": "…", "entity_type": "route_chokepoint", "canonical_name": "Bohai Strait",
  "as_of": "2026-09-18T19:40:00+00:00",
  "score": {
    "value": 44.8, "band": "elevated",
    "components": [
      {"key": "linked_score", "property": "cii_score", "value": 29.5, "source": "China", "readings": 1, "weight": 0.5, "contribution": 14.8},
      {"key": "active_links", "value": 2, "weight": 15, "contribution": 30.0}
    ]
  },
  "learned_scores": [{"property": "risk_score", "value": 0.71}],
  "relationships": [
    {"relationship_type": "chokepoint_carries_commodity", "direction": "outgoing", "total": 5,
     "entities": [{"id": "…", "name": "Wheat", "entity_type": "commodity"}]},
    {"relationship_type": "chokepoint_borders_country", "direction": "outgoing", "total": 1,
     "entities": [{"id": "…", "name": "China", "entity_type": "country"}]}
  ],
  "relationships_total": 6,
  "activity": {
    "active": [{"id": "…", "name": "Typhoon Ragasa", "entity_type": "natural_hazard",
                "relationship_type": "hazard_threatens_chokepoint", "direction": "incoming",
                "starts": "2026-09-17T00:00:00+00:00", "ends": "2026-09-20T00:00:00+00:00"}],
    "recent_count": 1
  },
  "signals": [{"id": "…", "name": "China tightens Bohai shipping lanes", "entity_type": "news_item",
               "at": "2026-09-18T09:12:00+00:00", "matched": "Bohai Strait"}],
  "signal_days": 7,
  "timed_types": ["event", "natural_hazard", "news_item"],
  "nearby": {
    "radius_km": 300, "available": true, "total": 2,
    "active": [{"id": "…", "name": "Dust storm", "entity_type": "weather_alert", "km": 61.4,
                "ends": "2026-09-20T00:00:00+00:00"}]
  }
}
```

### `relationships`

Grouped by relationship type and direction, largest group first. Each group
carries its `total` and names its first six members, so a chokepoint's five
commodities are all there while a country's two thousand assets are a count.
Each member carries `glance`: the `glance_properties` it has a number for,
in the order asked.

Each named neighbour also carries `active_count` and `mention_count`: timed
entities active beside it (any relationship but a mention, the subject
excluded) and coverage naming it inside the signal window. Counts, never
names, so a market instrument's brief can say "Wheat: 3 active around it, 12
headlines" without listing entities the caller has not been screened for.

### `activity`

Neighbours whose entity type declares a `time_binding`, classified against
`as_of`. A neighbour is **active** while its `valid_to` is in the future, or —
when the binding has no end — for fourteen days after its `valid_from`. It is
**recent** when it began or ended within thirty days. Types without a time
binding do not appear here; declare one on the type to bring it in.

### `nearby`

What is active within `radius_km` (300) of the entity's own position,
whether or not an edge joins them. A hazard that arrives from a feed carries
no relationship to the chokepoint it sits beside; the ontology knows where
both are, and that is enough. Every entity type with both a `time_binding`
and a `geo_binding` is searched through its own declared binding (lat/lon,
WKT or GeoJSON, centroid for shapes), with the same rule for *active* as
`activity` above. Rows are nearest first, at most six; `total` counts all of
them. The subject's position is read from the properties the caller may see,
so a withheld geometry places nothing, and each hit passes subject scope,
object policy and markings before it is named.

Distance is measured by PostGIS. Where the database lacks it, `available` is
`false` and the list is empty; the rest of the brief answers as before. The
section is present only on the API read: recorded scores do not include it,
because proximity is context, not a score component.

### `signals`

When the project declares a [`text_mention`](text-mention-linking.md)
relationship type targeting this entity's type, signals are the entities
linked to it by those edges inside the window, newest first
(`signal_source: "text_mention"`), and `signal_total` counts the whole
window while `signals` holds the first six. Those edges are never counted as
activity. Otherwise the brief scans names itself (`signal_source:
"name_scan"`):

Timed entities (any type in `timed_types`) whose bound `valid_from` (the
sync timestamp when the binding names no start) falls within `signal_days` and whose
name contains the entity's name or a neighbour's, newest first, at most six.
This is name matching, not a relationship: the feeds that make up "what is
going on" — news, advisories — mostly arrive with no edges, and the brief is
where an operator expects to see them anyway. `matched` says which name hit.
Names shorter than four characters are never searched for.

A bound instant may be an ISO 8601 string, a date, or a Unix epoch in seconds or milliseconds (as a number or a digit string) at or above 1e9; smaller numbers such as a year or a `yyyymmdd` integer are not instants and leave the side unbounded.

### `score`

A sum of named parts, capped at 100, with `band` one of `low` (< 25),
`elevated` (< 50), `high` (< 75), `severe`. The parts and their weights are in
the response so a reader can disagree with one number rather than distrust
the whole:

| Part | Reads | Contribution |
| --- | --- | --- |
| `linked_score` | The worst `score_property` value on the entity or any neighbour (`source` names it, `readings` counts them). | value × 0.5 |
| `active_links` | Count of active timed neighbours. | 15 each, capped at 30 |
| `signals` | Count of signals returned. | 2 each, capped at 20 |

`score` is `null` — not zero — when no part had anything to read. An entity
with no scored neighbours, nothing active and no signals has not been found
calm; it has been found unobserved.

### `trend`

The recorded `brief_score` timeline for the last seven days, one point per
day, and `delta` across it (`null` with fewer than two points). It is
written by the scheduled scorer below, so it is empty until that has run
twice.

### Recording scores

A type whose `summary_card` declares a brief —

```json
{"brief": {"score_property": "cii_score"}}
```

— is *briefed*: the card shows the brief for its entities, and the scheduled
task `brief_scoring_1h` (twenty past every hour by default) computes the same
score for each of them and appends it as a direct `brief_score` observation,
one per entity per hour bucket (re-running inside the hour replays). An
entity the brief finds nothing to score gets no observation: an absence
recorded as a zero would draw a calm line for an unobserved place. The
scorer runs with system authority; a score is a number about a
neighbourhood, not a property of anyone in it.

Scoring reads the same governed inputs as the card, but stops once the score
is computed. It does not read trend history or neighbor drill-down counts;
the card read continues to include those details.

That timeline is the card's trend, a property the map can colour by
(`brief_score` is a timeline property like any other), and the feature
history a learned score will be trained on.

Settings: `scheduled_brief_scoring_enabled`, `scheduled_brief_scoring_cron`,
`scheduled_brief_scoring_pass_limit` (entities per type per pass, 1,000).

### What changed: `GET /api/network/entity-scores`

```http
GET /api/network/entity-scores?project_id=...&entity_type=route_chokepoint&limit=50
```

Every entity with a recorded `brief_score` in the last seven days, biggest
move first: `{id, name, entity_type, score, band, recorded_at, delta, days}`,
where `delta` is the latest score minus the earliest in the window (`null`
with one reading) and `points` is one reading per day across the window, oldest
first, for a sparkline. It never recomputes a brief; it reads what the scorer
wrote, so a hundred rows cost one query. Entities the caller may not see are
dropped the same three ways the brief drops them: subject scope, marking,
object policy. `entity_type` is optional; `limit` is at most 500.

### `learned_scores`

Every numeric `*_score` property on the entity itself. This is where a model
deployment's writeback lands (the `model_inference` ontology operation writes
its outputs to entity properties), so a learned score appears here beside the
named-parts score rather than folded into it.

## Bounds

At most 200 relationships are read, 40 signal candidates are scanned before
policy screening, and `signal_days` is capped at 90.

Canonical-name candidate selection and matched-name attribution use PostgreSQL case rules, including dotted Turkish letters and Greek sigma.
