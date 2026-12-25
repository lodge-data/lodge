# Region boundaries

Natural Earth cultural vectors, public domain
(https://www.naturalearthdata.com/about/terms-of-use/):

- `ne-50m-countries.json`: 1:50m admin-0 countries, `ogr2ogr -simplify 0.02`
- `ne-10m-states.json`: 1:10m admin-1 states and provinces worldwide,
  `ogr2ogr -simplify 0.05` (the 1:50m set covers only a few countries)

Both carry `COORDINATE_PRECISION=3` and only `{id, name, country}` properties.
Served by `GET /api/network/geo/regions/{country|state}` (backend/api/network/geo.py);
the geographic pane's Regions mode fetches whichever level it draws, counts
placed entities per feature, and fills them; see `geo/geoRegions.ts`.
