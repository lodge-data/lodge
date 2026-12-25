# Spatial-proximity linking

The feeds that make up "what is going on" arrive with a place and no edges.
A storm has coordinates, not a headline naming the strait it sits beside, so
until an edge joins them nothing downstream — the entity brief's activity,
the graph, counts per chokepoint — can read the storm as being about the
strait.

Spatial-proximity linking is a deterministic inference mode on a
**relationship type**: every entity of the type's `from_entity_type` gets one
edge to every entity of the `to_entity_type` within `radius_km` of it, read
through each type's declared geo binding (lat/lon, WKT or GeoJSON; shapes are
measured from their centroid). No model is involved. Each edge carries
`distance_km` and `radius_km`.

## Declare it

```http
PATCH /api/admin/ontology/relationship-types/{id}
{
  "inference_enabled": true,
  "inference_policy": {"mode": "spatial_proximity", "radius_km": 300}
}
```

| Field | Meaning |
| --- | --- |
| `mode` | `spatial_proximity`. See [text-mention linking](text-mention-linking.md) for the other modes. |
| `radius_km` | Required. How far "beside" reaches, 0.1–5000 km. |
| `from_entity_filters`, `to_entity_filters` | Optional. Which sources and targets take part: a scalar means the property must equal it; a range `{"min": 4, "max": 9, "allow_missing": true}` must contain the property's numeric value, and with `allow_missing` an entity that carries no such property passes. `{"magnitude": {"min": 4, "allow_missing": true}}` keeps quakes of magnitude 4 and up together with every flood and storm. |

Both types must declare a `geo_binding`; a pass over a type without one
records `unplaced_type` and writes nothing. A `spatial_proximity` type is
never offered to the agent projector.

## When it runs

A scheduled task (`spatial_proximity_linking_5m`, every five minutes by
default) walks every project with an enabled `spatial_proximity` type and
links the sources that claim an instant inside the lookback (48 hours; the
instant is `valid_from`, the column the source type's time binding fills,
falling back to when a sync last touched the row). At most 5,000 sources per
type per pass. Edges that already exist are skipped, so a missed tick costs
nothing and a double tick writes nothing twice.

Distance is measured by PostGIS. Where the database lacks it, the pass
records `unavailable: true`, writes nothing, and the next tick tries again.

Settings: `scheduled_spatial_proximity_linking_enabled`,
`scheduled_spatial_proximity_linking_cron`,
`scheduled_spatial_proximity_lookback_hours`,
`scheduled_spatial_proximity_pass_limit`.

A backfill over history is the same function with no lower bound:

```python
from backend.modules.ontology.proximity.spatial_proximity import link_project_spatial_proximity
link_project_spatial_proximity(session, project_id=..., tenant_id=..., since=None, limit=50_000)
```
