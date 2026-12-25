# USGS Earthquakes connector

The USGS Earthquakes connector reads USGS rolling earthquake summary
feeds. By default it materializes events as DataTables with latitude,
longitude, and derived geometry columns suitable for geographic
workspaces.

## 1. Choose a feed

No credentials are required.

| Field | Required | Default | Notes |
|---|---:|---|---|
| Feed | No | `all_day` | One of `all_hour`, `all_day`, `all_week`, or `all_month`. |
| Include derived geometry | No | `true` | Adds `geom_wkt` and `geom_geojson` columns for map testing. |
| Materialize tables | No | `true` | When on, events land in DataTables. When off, records are ingested as documents. |

## 2. Add the connector

In Lodge, go to **Admin -> Connectors -> Add connector** and choose
**USGS Earthquakes**.

## 3. Sync behavior

The connector fetches the selected USGS feed and upserts earthquake
events into a DataTable when `materialize_tables=true`. `all_hour` is
best for tight polling tests; larger feeds are better for backfills or
map demos.

The provider updates the `all_hour` feed roughly every minute. Polling
more frequently than that is usually wasteful.

## Troubleshooting

**Rows do not change on every sync.**
USGS rolling feeds update at provider cadence. Use `all_hour` for the
smallest and freshest window.

**Map layers do not detect geometry.**
Keep `include_derived_geometry=true` so Lodge stores WKT and GeoJSON
columns in addition to raw latitude and longitude.

