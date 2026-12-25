# Hacker News connector

The Hacker News connector polls the public Firebase API at
`https://hacker-news.firebaseio.com/v0/` and materializes the six
ranking lists into a single DataTable, composite-keyed by
`(stream, item_id)`.

No credentials are required; the API is fully public.

## 1. Configure

| Field | Required | Default | Notes |
|---|---:|---|---|
| Ranking lists | No | all six | Subset of `topstories`, `newstories`, `beststories`, `askstories`, `showstories`, `jobstories`. |
| Max items per stream per sync | No | `30` | 1 - 500. The default mirrors the HN front-page view. |
| Output DataTable name | No | `hackernews_items` | Display name for the materialized DataTable. |
| HTTP User-Agent | No | `LodgeHNBot/1.0` | Identifies the bot in HN's request logs. |
| Per-request timeout (seconds) | No | `30` | 5 - 120. |

## 2. Add the connector

In Lodge, go to **Admin -> Connectors -> Add connector** and choose
**Hacker News**.

## 3. Sync behavior

Each sync fetches the configured ranking endpoints
(e.g. `/v0/topstories.json`), then fetches each ranked item id via
`/v0/item/<id>.json`. With the default config (six streams, 30 items
each), every sync issues `6 + 6*30 = 186` HTTP requests against the
Firebase API.

There is no real cursor — HN rankings are a snapshot, not a log. Each
sync **upserts** by `(stream, item_id)`. An item that climbs the
ranking will have its `rank` / `score` / `descendants` columns updated
on every sync. An item that falls off a ranking will remain in the
DataTable with its last-observed state; filter on
`synced_at >= NOW() - <window>` to query "currently ranked" items.

Per-item errors (HN returns `null` for deleted items even when they
appear in the ranking list) are logged and skipped — one ghosted item
does not abort the sync.

## 4. Output DataTable

| Column | Type | Notes |
|---|---|---|
| `stream` | string | One of the six ranking list names. Part of primary key. |
| `item_id` | int | HN item id. Part of primary key. |
| `rank` | int | 1-indexed position within the stream on this sync. |
| `type` | string | `story`, `job`, `poll`, `pollopt`, or `comment`. |
| `by` | string | Submitter username. |
| `time` | int | Unix submission timestamp. |
| `time_iso` | ISO timestamp | Derived from `time`, UTC. |
| `title` | string | Item title. |
| `url` | string | External link, or null for self-posts. |
| `score` | int | Upvote count. |
| `descendants` | int | Total comment count. |
| `text` | string | Self-post body or job description. |
| `kids_count` | int | Number of top-level comment IDs (not recursive). |
| `dead` | bool | True for flagged/dead items. |
| `deleted` | bool | True for explicitly deleted items. |
| `synced_at` | ISO timestamp | When this row was observed. |

## 5. Scope and limits

v1 fetches the items that appear in the configured ranking lists.
Out of scope (file as a separate connector if needed):

- Comment threads (recursive walking of `kids`).
- User profiles via `/v0/user/<id>.json`.
- The realtime `/v0/updates.json` watcher.
- The `/v0/maxitem.json`-driven backfill of every item ever posted.

## Troubleshooting

**The same story appears multiple times.**
Stories often appear in both `topstories` and `newstories` (or
`beststories`). The composite key `(stream, item_id)` keeps both as
separate rows so the operator can see which list each row came from.
Deduplicate downstream with `SELECT DISTINCT item_id, ...`.

**`rank` shows a stale position.**
The `rank` column reflects the last sync where this `(stream, item_id)`
was observed. If a story has fallen off the list since then, the rank
will not be updated. Use `synced_at` to filter to fresh rows.

**No data on first sync.**
The Firebase API occasionally returns transient 5xx errors. Each list
endpoint and item fetch is logged on failure. Check the connector's
sync logs for "list returned HTTP" or "item id=X returned HTTP"
warnings.
