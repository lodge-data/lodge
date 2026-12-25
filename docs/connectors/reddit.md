# Reddit connector

The Reddit connector polls Reddit's anonymous JSON endpoints
(`reddit.com/r/<sub>/<sort>.json`) for the configured subreddit
rankings and materializes them into a single DataTable keyed by
`(subreddit, post_id)`.

No credentials required. Uses Reddit's free anonymous tier — limited to
roughly **10 requests per minute per IP**, which caps the connector
at ~20 subreddits with `default_sync_interval=60min`.

## 1. Configure

| Field | Required | Default | Notes |
|---|---:|---|---|
| Subreddit names | Yes | None | Without the `r/` prefix; max 20 per connector. |
| Sort | No | `hot` | One of `hot`, `new`, `top`, `rising`, `controversial`. |
| Top window | No | `day` | Only used when `sort=top` or `sort=controversial`. One of `hour`, `day`, `week`, `month`, `year`, `all`. |
| Max posts per subreddit per sync | No | `50` | 1 - 1000. Paginated internally at 100/page. |
| Include NSFW (over_18) posts | No | `False` | When false, posts with `over_18=true` are skipped. |
| Output DataTable name | No | `reddit_posts` | |
| HTTP User-Agent | No | `LodgeRedditBot/1.0` | Reddit blocks default UAs. |
| Per-request timeout (seconds) | No | `30` | 5 - 120. |

## 2. Add the connector

In Lodge, go to **Admin -> Connectors -> Add connector** and choose
**Reddit**.

## 3. Sync behavior

Each sync fetches `/r/<subreddit>/<sort>.json` for every configured
subreddit. There is no real cursor — the same post can be ranked
differently on successive syncs (a `hot` post climbs/falls, a `top`
post enters or leaves the window). Rows upsert by `(subreddit,
post_id)`, so the latest observed score, rank, and comment count
overwrite stale snapshots.

Posts that fall off the ranking between syncs persist in the table
with their last-observed state. Filter on
`synced_at >= NOW() - <window>` to query "currently ranked" rows.

Per-subreddit errors (private subreddit → 403, banned → 403,
nonexistent → 404) are logged and skipped — one bad subreddit does not
abort the others.

## 4. Output DataTable

| Column | Type | Notes |
|---|---|---|
| `subreddit` | string | Configured subreddit. Part of primary key. |
| `post_id` | string | Reddit's base36 post identifier. Part of primary key. |
| `sort` | string | Which sort this row was pulled under. |
| `rank` | int | 1-indexed position within the sort at sync time. |
| `title` | string | Post title. |
| `author` | string | Submitter username (or `[deleted]`). |
| `created_utc` | int | Unix submission timestamp. |
| `created_iso` | ISO timestamp | Derived from `created_utc`, UTC. |
| `score` | int | Net upvotes at sync time. |
| `upvote_ratio` | float | Fraction of upvotes; 0.0 - 1.0. |
| `num_comments` | int | At sync time. |
| `permalink` | string | Full `reddit.com` URL to the post page. |
| `url` | string | External link URL (equals permalink for self-posts). |
| `selftext` | string | Self-post body. |
| `is_self` | bool | True for text posts; false for link/media posts. |
| `over_18` | bool | NSFW marker. |
| `stickied` | bool | True for sticky posts. |
| `spoiler` | bool | True for spoiler-tagged posts. |
| `domain` | string | E.g. `self.programming`, `github.com`. |
| `flair_text` | string | Link flair text when set. |
| `synced_at` | ISO timestamp | When the row was observed. |

## 5. Scope and limits

- v1 supports the anonymous JSON endpoints only. OAuth (100 req/min
  vs ~10 anonymous) is a separate connector when an operator needs
  the headroom.
- Public subreddits only. Private and quarantined subreddits return
  403 anonymously and are logged + skipped.
- Comment threads are not fetched. Each row is a post; downstream
  consumers can hit `/comments/<post_id>.json` separately if needed.

## Troubleshooting

**Subreddit returns 403 anonymously but works in a logged-in browser.**
The subreddit is quarantined or restricted to authenticated users.
Reddit's anonymous tier cannot access these. The connector logs the
403 and skips the subreddit; other configured subreddits still sync.

**"Reddit rate-limited the connection check" / 429s on sync.**
Anonymous tier is ~10 req/min. If you have multiple Reddit connectors
or a tight sync schedule, stagger them. Default config (20 subreddits,
once per hour) is ~20 requests per hour — well below the limit.

**Score and rank don't match what I see in the app.**
Snapshot values from the API at sync time; the app shows live values.
Next sync overwrites with newer counts.

**Posts I expect aren't showing up.**
Check `Include NSFW (over_18) posts` if the subreddit's content is
flagged. Stickied posts always rank first and may push other posts
past your `max_posts_per_subreddit_per_sync` cap.
