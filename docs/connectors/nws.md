# National Weather Service connector

The National Weather Service connector reads the public
`api.weather.gov` API and materializes two DataTables: the alerts currently
in effect, and the NWS zones (forecast, county, or fire) those alerts refer
to, each with its polygon. Together they are the weather layer of a
situational map: zones drawn as ground shapes, alerts related to the zones
they cover, and a derived severity written onto each zone.

No credentials are needed. NWS asks every client to identify itself, so the
connector sends the `contact` you configure as its User-Agent.

## 1. Add the connector

1. Type: **National Weather Service**.
2. `states`: the two-letter codes to load, for example `IA`, `MO`. The zones
   stream fetches every zone of each listed state (one request per zone, a
   few dozen to a few hundred per state), and active alerts are narrowed to
   those touching these states. With no states the alerts stream returns every
   active alert nationwide and the zones stream returns nothing.
3. `zone_types`: `forecast` by default; add `county` or `fire` when alerts in
   your area reference them (`affected_zone_ids` shows which).
4. `contact`: an email or URL NWS can reach you at.

## 2. What the tables hold

`active_alerts`, one row per alert (primary key `alert_id`):
`event`, `severity` (Extreme, Severe, Moderate, Minor, Unknown), `certainty`,
`urgency`, `status`, `message_type`, `category`, `headline`, `description`,
`instruction`, `area_desc`, `sender_name`, `sent`, `effective`, `onset`,
`expires`, `ends`, `affected_zone_ids` (a JSON array of zone ids such as
`["IAZ001","IAZ002"]`), `affected_zone_count`, and `geom_geojson` (the alert's
own polygon as GeoJSON text, present on warnings, absent on most advisories).

`zones`, one row per zone (primary key `zone_id`): `zone_id`, `name`,
`state`, `zone_type`, `forecast_office`, `zone_url`, `geom_geojson`.

## 3. Map it onto the ontology

Verified end to end with Iowa (`states: [IA]`): 99 zones, 7
alerts touching the state, 49 `affects` edges, 47 zones carrying a derived
severity.

- Entity type `weather_zone` with a `geometry` property (type `geometry`), a
  geo binding of kind `geojson` on it, and an `active_alert_severity` enum
  property (`Extreme`, `Severe`, `Moderate`, `Minor`, `Unknown`). Map `zones`
  with `zone_id` as the identity AND as the name column (the writeback below
  matches zones by name), `name` onto a `zone_name` property, and
  `geom_geojson` onto `geometry` (mapping type `geometry`). Every zone then
  draws as a ground shape on the map.
- Entity type `weather_alert` with `severity` (enum), `event`, `headline`,
  `effective`, `expires` (strings) and an optional `geometry` property bound
  the same way. Map `active_alerts` with `alert_id` as the identity and a
  name template such as `{event}: {area_desc}`.
- Relationship type `affects` from `weather_alert` to `weather_zone`. In the
  alerts mapping add a relationship mapping with `source_columns:
  ["affected_zone_ids"]`, `source_value_format: json_array`,
  `target_identity_columns: ["zone_id"]` and the zones mapping as the target.
  One alert row fans out to one edge per zone.

## 4. Derive a per-zone severity

A SQL transform over the `active_alerts` table (input name `alerts`):

```sql
WITH ranked AS (
  SELECT unnest(from_json(affected_zone_ids, '["VARCHAR"]')) AS zone_id,
         CASE severity WHEN 'Extreme' THEN 4 WHEN 'Severe' THEN 3
                       WHEN 'Moderate' THEN 2 WHEN 'Minor' THEN 1 ELSE 0 END AS rank
  FROM alerts
  WHERE expires IS NULL OR TRY_CAST(expires AS TIMESTAMPTZ) > now()
)
SELECT zone_id,
       CASE max(rank) WHEN 4 THEN 'Extreme' WHEN 3 THEN 'Severe'
                      WHEN 2 THEN 'Moderate' WHEN 1 THEN 'Minor' ELSE 'Unknown' END AS severity,
       count(*) AS active_alerts
FROM ranked GROUP BY zone_id
```

Then a pipeline with two nodes and a `connector_completion` trigger on the
NWS connector (plus a manual trigger): `transform_run` (that transform) and
`property_writeback` with `entity_type: weather_zone`, `property_name:
active_alert_severity`, `value_field: severity`, `match_by: name`,
`match_field: zone_id`, `upstream_node_key` set to the transform node. Run
the connector on its own schedule; every completed sync re-derives the
severities. Zones the sync did not load (a neighbouring state's zones named
by an alert) come back `unmatched` in the node counts, which is expected.

Do not put a `connector_sync` node for this connector inside that pipeline:
pipeline-dispatched syncs stage rows into the existing tables, and tables
created by the connector commit through the catalog, so the node retries and
fails ("Iceberg tables commit through the catalog and cannot stage").

Colour the map by `active alert severity` (Color and legend) and switch on
the precipitation radar overlay (Map style...) for the full picture.
