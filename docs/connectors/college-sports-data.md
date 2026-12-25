# College sports data connectors

Lodge supports two related read-only API connectors:

- **CollegeFootballData.com** (`college_football_data`)
- **CollegeBasketballData.com** (`college_basketball_data`)

Both services use bearer API keys and publish Swagger/OpenAPI
documentation:

- CFBD docs: [api.collegefootballdata.com/api/docs](https://api.collegefootballdata.com/api/docs/?url=/api-docs.json)
- CBBD docs: [api.collegebasketballdata.com](https://api.collegebasketballdata.com/)

## 1. Get an API key

Create a key from the provider's site:

- CFBD: [collegefootballdata.com/key](https://collegefootballdata.com/key)
- CBBD: [collegebasketballdata.com/key](https://collegebasketballdata.com/key)

Paste the key into Lodge as the connector's **API key**. Lodge stores
it encrypted and sends it as:

```http
Authorization: Bearer YOUR_KEY
```

If you paste a value that already starts with `Bearer `, Lodge strips
the prefix and sends exactly one bearer prefix.

## 2. Configure streams

The football connector defaults to a compact catalog sync:

- `teams`
- `conferences`
- `venues`

The basketball connector also includes `games` by default because
CBBD supports that endpoint without a season filter.
- `games`

To sync other datasets, set **Streams** to one or more supported
stream names from the connector form. Each stream becomes one
DataTable snapshot. Common choices include:

- Football: `rankings`, `srs_ratings`, `elo_ratings`,
  `team_season_stats`, `player_season_stats`, `records`, `lines`,
  `recruiting_players`, `recruiting_teams`, `plays`
- Basketball: `rankings`, `srs_ratings`, `adjusted_ratings`,
  `elo_ratings`, `team_season_stats`, `player_season_stats`,
  `lines`, `recruiting_players`, `recruiting_teams`, `team_roster`

The connector form exposes shared filters such as season/year, team,
conference, week, season type, recruiting classification, and date
range. Lodge omits optional filters unless you set them, so the
provider returns the broadest dataset the endpoint supports.

For endpoints whose OpenAPI description has conditional rules, Lodge
builds request slices automatically. It reads provider discovery
endpoints such as football historical Elo ratings, football recruiting
team rankings, basketball games, teams, conferences, and football
calendar weeks, then fans out only across legal partitions. For example:

- football streams that require `year` can auto-slice by the finite
  set of season years discovered from historical Elo ratings;
- football `recruiting_players` can auto-slice by the finite set of
  recruiting years discovered from `recruiting_teams`, then fall back
  to discovered teams only if the provider does not return years;
- football `game_team_stats` can use one configured year and discovered
  calendar weeks;
- basketball streams that require `season` can auto-slice by the
  finite set of seasons discovered from `games`;
- basketball shooting stats can use one configured season and discovered
  conferences;
- basketball team play and lineup streams can use one configured
  season and discovered teams.

This means "all available" syncs do not require guessing years or
seasons in the form. Select streams such as `recruiting_players`,
`player_season_stats`, or `team_roster`, leave **Season year** /
**Season** and **Partition values > Years/Seasons** blank, and keep
**Auto-discover partitions** enabled. Lodge discovers the available
provider years or seasons and requests one legal slice per value.

Use **Partition values** when you want an explicit backfill set, such
as multiple years, seasons, weeks, teams, conferences, player IDs, or
game IDs. Lodge expands those lists into separate provider-safe
requests and stops before exceeding **Max requests per stream**.
Streams still fail validation before sync when no legal partition can
be inferred from config or provider discovery.

## 3. Sync behavior

These connectors materialize API responses as DataTables by default.
Nested JSON objects are flattened into safe snake_case columns; arrays
are stored as compact JSON text. Re-syncs snapshot the selected
stream again, which is appropriate for provider APIs that return a
bounded filtered dataset rather than an append-only event log.

Use daily or manual syncs unless your access tier explicitly supports
higher call volume. Provider-side 401/403 responses show as
`auth_revoked`; rotate the stored API key from the connector row in Pipelines to
recover.
