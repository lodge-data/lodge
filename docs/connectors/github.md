# GitHub Issues + PRs connector

The GitHub connector pulls issues and pull requests from configured
repositories via the REST API. GitHub treats pull requests as a
subtype of issue, so a single `/repos/{owner}/{repo}/issues` call
returns both — the `is_pull_request` column distinguishes them.

Click **Sign in with GitHub**, choose an installed GitHub account, and select
repositories by name. Lodge uses a GitHub App whose repository access is the
intersection of the app installation and the signed-in user's permissions.
Operators register the app. Users select **Choose repositories on GitHub** to install it, then **Refresh accounts** in Lodge; they do not create access tokens.
See [account access](account-access.md) for ownership, sharing, and revocation.
Existing PAT-backed connections retain their existing project access until
explicitly reconnected.

## 1. Configure

| Field | Required | Default | Notes |
|---|---:|---|---|
| Repositories | Yes | None | List of `owner/repo` slugs; max 20 per connector. |
| Include closed issues/PRs | No | `True` | When false, syncs only currently-open items (reopens still picked up via cursor). |
| Max issues per repo per sync | No | `500` | 1 - 10000. Paginated at 100/page. |
| Output DataTable name | No | `github_issues` | |
| HTTP User-Agent | No | `LodgeGitHubBot/1.0` | |
| Per-request timeout (seconds) | No | `30` | 5 - 120. |

## 2. Add the connector

In Lodge, go to **Admin -> Connectors -> Add connector** and choose
**GitHub Issues + PRs**.

## 3. Sync behavior

Each sync paginates `/repos/{owner}/{repo}/issues?state=all&since=<cursor>`
for every configured repository. The per-repo cursor advances to the
latest emitted `updated_at`, so subsequent syncs only fetch issues
that have been created, edited, reopened, closed, or commented on
since the prior sync.

Per-repo errors (repo outside the authorized installation → 403, missing
repo → 404, rate-limited → 429/403-with-rate-limit-body) are logged
and skipped. The error taxonomy distinguishes:

- 401 → `auth_revoked` (token bad/revoked)
- 403 with "rate limit" / "abuse" in body → `rate_limited`
- 403 otherwise → `permission_drift` (scope mismatch)
- 404 → `config_invalid` (operator fixable: bad repo slug)

## 4. Output DataTable

| Column | Type | Notes |
|---|---|---|
| `repo` | string | `owner/repo` slug. Part of primary key. |
| `number` | int | Issue/PR number within the repo. Part of primary key. |
| `is_pull_request` | bool | True for PRs, false for plain issues. |
| `title` | string | |
| `state` | string | `open` or `closed`. |
| `author` | string | Submitter `login`. |
| `body` | string | Issue/PR body markdown. |
| `comments_count` | int | At sync time. |
| `labels` | string | Comma-joined label names. |
| `assignees` | string | Comma-joined assignee logins. |
| `created_at` | ISO timestamp | |
| `updated_at` | ISO timestamp | Used as cursor. |
| `closed_at` | ISO timestamp | Null when open. |
| `merged_at` | ISO timestamp | Null for issues and unmerged PRs. |
| `html_url` | string | `github.com` URL. |
| `synced_at` | ISO timestamp | When row was observed. |

## 5. Scope and limits

- The source reads issues and pull requests; it does not read commits or releases.
- Per-repository and per-sync limits are configurable in Advanced settings.
- Provider rate limits apply across connections using the same authorized account.

## Troubleshooting

**GitHub rejects account access (401).**
Reconnect the account. Its authorization may have expired or been revoked.

**A repository is unavailable (403 or 404).**
Confirm that both the signed-in user and the GitHub App installation can access
it. Use **Choose repositories on GitHub** to update the installation, then refresh
the account list. Organization policy may require administrator approval.

**A sync is rate limited.**
Other connections using the same account share the provider budget. Retry timing
uses GitHub’s response headers. Reducing the sync frequency or selected
repositories reduces requests.
