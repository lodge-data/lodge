# Country and state geometry for entities

A project that models countries or states usually has them as entities with a
name and no shape. The regions map mode already ships Natural Earth polygons
for both (`backend/data/geo/`). The attach endpoint copies each polygon onto
the entity that stands for it, so the entity draws as a zone, contains the
things inside it, and keys the choropleth by its own geometry instead of by
name.

```
POST /api/network/geo/regions/{kind}/attach
```

`kind` is `country` (242 Natural Earth 50m features, code = ISO3) or `state`
(4596 admin-1 features, code = Natural Earth id such as `ARG-1309`). The body:

| field | meaning |
| --- | --- |
| `project_id` | the project whose entities receive the polygons |
| `entity_type` | the type name, for example `country` |
| `match_by` | `name` (default) or `code` |
| `code_property` | with `match_by: code`, the property holding the feature code |
| `geometry_property` | the property that receives the polygon, default `geometry` |
| `dry_run` | report the matches without writing anything |

The caller needs `ontology.schema.write` on the project: the type gains a
`geometry` property and a `geojson` geo binding when it has neither, which is
the same write the type editor performs. A type bound to lat/lon point
properties keeps those properties but switches to the polygon binding, since
the shape now places the entity. A type already bound to a different geometry
property is refused; attach to that property instead.

Name matching folds accents, case and punctuation, so `Cote d'Ivoire` matches
`Côte d'Ivoire`. A name that matches nothing is listed under `unmatched` and is
never guessed. A name that two entities share is listed under `ambiguous` and
both are left alone; give those entities a code property and rerun with
`match_by: code`. The response reports `matched`, `unmatched` and `ambiguous`
along with the entity type's id.

Run it with `dry_run: true` first, fix the names the report lists, then run it
for real. After the write, the projection recompute the endpoint queues makes
the zones appear on the map, and the regions mode `geo_region_entity_type`
setting keys the choropleth to the same entities.
