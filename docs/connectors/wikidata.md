# Wikidata (SPARQL) connector

The Wikidata connector runs an operator-supplied SPARQL `SELECT` query
against the Wikidata Query Service
([query.wikidata.org/sparql](https://query.wikidata.org/sparql)) and
materializes the result rows into a DataTable. The DataTable schema is
**dynamic** — one column per projected SPARQL variable, plus a
`synced_at` timestamp.

No credentials required.

## 1. Write a SPARQL query

The Wikidata Query Service interface is the easiest way to author and
test a query before configuring it in Lodge:
[query.wikidata.org](https://query.wikidata.org/). Copy the working
query into the connector config when ready.

Example: top 10 most populous cities.

```sparql
SELECT ?city ?cityLabel ?population WHERE {
  ?city wdt:P31/wdt:P279* wd:Q515.
  ?city wdt:P1082 ?population.
  SERVICE wikibase:label { bd:serviceParam wikibase:language "en". }
}
ORDER BY DESC(?population)
LIMIT 10
```

## 2. Configure

| Field | Required | Default | Notes |
|---|---:|---|---|
| SPARQL SELECT query | Yes | None | Must start with `SELECT` (after any `PREFIX` lines). `CONSTRUCT`/`DESCRIBE`/`ASK`/`INSERT`/`DELETE` are rejected. Max 64 KB. |
| Primary-key variable | No | inferred | SPARQL variable used to upsert rows. Inferred from `item` -> `entity` -> `id` -> `uri` -> first projected variable. |
| Output DataTable name | No | `wikidata_results` | |
| HTTP User-Agent | No | `LodgeWikidataBot/1.0` | WDQS blocks default UAs. Override with one that identifies your application and contact for high-volume use. |
| Max result rows per sync | No | `10000` | 1 - 100000. Client-side cap. Add a `LIMIT` clause to the query for politeness on the server. |
| Request timeout (seconds) | No | `60` | WDQS itself enforces a 60s execution limit; pick >= that. |

## 3. Add the connector

In Lodge, go to **Admin -> Connectors -> Add connector** and choose
**Wikidata (SPARQL)**.

## 4. Sync behavior

Each sync re-runs the configured query against WDQS and upserts the
result rows by the configured (or inferred) primary-key variable.
Items that fall out of the query result set between syncs persist in
the DataTable with their last-observed state — filter on `synced_at`
to query "currently matching" rows.

Rows whose primary-key variable is unbound (a SPARQL `OPTIONAL` block
with no match) are dropped rather than written with a null key.

## 5. Output DataTable

The schema is **dynamic** — one column per projected SPARQL variable,
plus `synced_at`. Column types are inferred from the SPARQL response's
typed literals:

- `xsd:integer` / `xsd:int` -> `int`
- `xsd:decimal` / `xsd:double` / `xsd:float` -> `float`
- `xsd:boolean` -> `bool`
- everything else (URIs, plain literals, language-tagged literals) -> `string`

## 6. Scope and limits

- v1 supports `SELECT` queries only. `CONSTRUCT` / `DESCRIBE` / `ASK`
  return RDF or boolean results that don't fit the tabular
  materialization shape.
- Single-page fetch: the connector reads the entire WDQS response in
  one request. There is no client-side pagination via `LIMIT` /
  `OFFSET`. Use a `LIMIT` clause in the query to bound result size on
  the server.
- Snapshot semantics — there is no real cursor. Operators who want
  time-series data should configure a slower sync cadence and rely on
  Lodge's DataTable transaction history.

## Troubleshooting

**"WDQS rejected the query (HTTP 400)".**
The SPARQL did not parse on the server. Common causes: an undeclared
prefix, a missing `wd:` or `wdt:` prefix declaration when not using
WDQS shortcuts, an unbalanced `{`. Test the query at
[query.wikidata.org](https://query.wikidata.org/) first.

**"WDQS rate-limited the connection check".**
The Query Service limits a single IP to roughly 60 requests per
minute. If you have multiple Wikidata connectors hitting WDQS from the
same Lodge deployment, stagger their sync schedules or merge them into
fewer connectors with broader queries.

**A query that worked in the WDQS UI returns 500 from the connector.**
Some queries that complete within WDQS's interactive 60s timeout still
fail under the connector's stricter request timeout. Raise
**Request timeout (seconds)** in the config, or simplify the query
with a tighter `LIMIT`.

**Rows persist after I edit the query to exclude them.**
The connector upserts by the primary-key variable; it does not delete
rows that fall out of the result set. Either:

- Filter your downstream queries on `synced_at >= NOW() - <window>`
- Purge the connector and re-sync from a clean state
