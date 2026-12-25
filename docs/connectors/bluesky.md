# Bluesky connector

The Bluesky connector polls the public AT Protocol AppView at
`https://public.api.bsky.app/xrpc/` and materializes the configured
author feeds into a single DataTable keyed by `(handle, post_uri)`.

No credentials required — the AppView is unauthenticated for read
operations.

## 1. Configure

| Field | Required | Default | Notes |
|---|---:|---|---|
| Bluesky handles | Yes | None | DNS-style handles (e.g. `bsky.app`, `jay.bsky.team`, `example.com`). Max 50 per connector. `@` prefix is tolerated. |
| Max posts per handle per sync | No | `100` | 1 - 1000. The API paginates at 100/page; the connector paginates internally to satisfy larger caps. |
| Initial lookback window (days) | No | `30` | First sync only — ignore posts older than this. Later syncs use the per-handle cursor. |
| Output DataTable name | No | `bluesky_posts` | |
| HTTP User-Agent | No | `LodgeBlueskyBot/1.0` | |
| Per-request timeout (seconds) | No | `30` | 5 - 120. |

## 2. Add the connector

In Lodge, go to **Admin -> Connectors -> Add connector** and choose
**Bluesky**.

## 3. Sync behavior

Each sync fetches one or more pages of each configured handle's
`app.bsky.feed.getAuthorFeed`. The feed is returned in reverse
chronological order; the connector paginates until either:

- `max_posts_per_handle_per_sync` is reached, or
- The next post's `indexedAt` is at or before the per-handle cursor
  (incremental syncs), or
- The next post is older than the initial-lookback floor (first
  sync), or
- The API returns no further pages.

Per-handle errors (handle does not resolve, AppView 5xx) are logged
and skipped — one bad handle does not abort the others. Engagement
counts (`like_count`, `repost_count`, `reply_count`, `quote_count`)
upsert on every sync, so the latest values overwrite stale snapshots.

## 4. Output DataTable

| Column | Type | Notes |
|---|---|---|
| `handle` | string | Configured handle the row was pulled under. Part of primary key. |
| `post_uri` | string | `at://did:plc:.../app.bsky.feed.post/<rkey>`. Part of primary key. |
| `cid` | string | Content identifier of the post record. |
| `author_did` | string | Author's DID (stable identifier). |
| `author_handle` | string | Handle at the time of the post (can differ from configured handle if user renamed). |
| `author_display_name` | string | Author's display name. |
| `text` | string | Post body. |
| `created_at` | ISO timestamp | Post creation time (`record.createdAt`). |
| `indexed_at` | ISO timestamp | When the AppView indexed the post. Used as cursor. |
| `reply_root_uri` | string | URI of the root post for thread replies. Null for top-level posts. |
| `reply_parent_uri` | string | URI of the immediate parent for replies. |
| `embed_type` | string | E.g. `app.bsky.embed.images#view`, `app.bsky.embed.external#view`. |
| `embed_external_url` | string | URL of the external link card (for `external#view` embeds). |
| `langs` | string | Comma-joined language codes from the post record. |
| `like_count` | int | At time of fetch. |
| `repost_count` | int | At time of fetch. |
| `reply_count` | int | At time of fetch. |
| `quote_count` | int | At time of fetch. |
| `synced_at` | ISO timestamp | When the row was observed. |

## 5. Scope and limits

- v1 fetches **author feeds only**. Search (`app.bsky.feed.searchPosts`),
  full thread expansion, custom feed generators, and follower/followee
  graphs are out of scope.
- Reposts and reply-fan-in cards that don't carry a `post` block are
  skipped — only normal posts materialize.
- Authenticated reads (private accounts, feed generators that require
  app passwords) are not supported.

## Troubleshooting

**A handle is rejected at check_connection with HTTP 400.**
The handle does not resolve. Handles are DNS-style — check for typos
and confirm the user still exists. The AppView treats `@user` and
`user` equivalently, but the wire format is bare (the connector strips
leading `@` for you).

**Engagement counts don't match what I see in the app.**
Counts are snapshots from the API at sync time; the user-facing app
shows live values. The next sync overwrites the row with newer counts.

**Some posts are missing.**
The author feed excludes posts marked as replies-to-non-followed-users
by default. Posts that have been deleted between syncs also stop
appearing. Already-emitted rows persist in the table with their last-
observed state.
