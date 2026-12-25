# SEC EDGAR connector

The SEC EDGAR connector pulls the recent filings index from
`data.sec.gov` for each configured company (CIK). One row per filing
in a single DataTable keyed by `(cik, accession_number)`. Per-CIK
cursor advances on `filing_date` so subsequent syncs only emit newly-
filed documents.

No credentials required. The SEC's fair-access policy **requires**
every client to identify itself with a User-Agent that includes
contact info; the default UA includes Lodge's, but operators expecting
high volume should override with their own email or URL.

## 1. Configure

| Field | Required | Default | Notes |
|---|---:|---|---|
| CIK identifiers | Yes | None | Any accepted form: `320193`, `"0000320193"`, `"CIK0000320193"`. Stored as 10-digit zero-padded. Max 50 per connector. |
| Filing type allowlist | No | All forms | E.g. `["10-K","10-Q","8-K","4"]`. Case-insensitive. |
| Max filings per CIK per sync | No | `100` | 1 - 1000. The submissions JSON includes the most recent 1000 inline. |
| Output DataTable name | No | `sec_filings` | |
| HTTP User-Agent | No | Lodge default | Override with `Your Name (you@example.com)` for high-volume use. |
| Per-request timeout (seconds) | No | `30` | 5 - 120. |

Look up a company's CIK at
[sec.gov/cgi-bin/browse-edgar](https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany).
Example CIKs: Apple `320193`, Microsoft `789019`, Tesla `1318605`.

## 2. Add the connector

In Lodge, go to **Admin -> Connectors -> Add connector** and choose
**SEC EDGAR**.

## 3. Sync behavior

Each sync fetches `submissions/CIK<cik>.json` for every configured CIK
(one request per CIK). The response includes the most recent 1000
filings inline plus pointers to older paginated files. v1 reads only
the inline recent block — sufficient for tracking ongoing filings, not
for full historical backfills.

Per-CIK cursor (`latest_filing_date`) skips filings at or before the
last seen date. Filings on the same date are de-duplicated by the
`(cik, accession_number)` composite key on subsequent syncs.

## 4. Output DataTable

| Column | Type | Notes |
|---|---|---|
| `cik` | string | 10-digit zero-padded. Part of primary key. |
| `accession_number` | string | E.g. `0000320193-26-000013`. Part of primary key. |
| `ticker` | string | First ticker from submissions metadata (often the primary listing). |
| `company_name` | string | Company name from submissions metadata. |
| `filing_type` | string | `10-K`, `10-Q`, `8-K`, `4`, `S-1`, etc. |
| `filing_date` | string | `YYYY-MM-DD`. Used as cursor. |
| `report_date` | string | Period of report (often differs from filing_date). |
| `acceptance_datetime` | string | EDGAR's acceptance timestamp. |
| `act` | string | Securities act under which it's filed (e.g. `34`). |
| `file_number` | string | SEC file number. |
| `film_number` | string | EDGAR film number. |
| `primary_doc` | string | Filename of the primary document. |
| `primary_doc_description` | string | Usually equals filing_type. |
| `primary_doc_url` | string | Direct `sec.gov/Archives/...` URL to the document. |
| `is_xbrl` | bool | |
| `is_inline_xbrl` | bool | |
| `size_bytes` | int | Submission size. |
| `synced_at` | ISO timestamp | When the row was observed. |

## 5. Scope and limits

- v1 reads only the inline `filings.recent` block (most recent 1000
  filings per CIK). Older filings live in paginated extra files
  referenced by `filings.files[]`; v2 can add a follow-paginate
  option for full historical backfills.
- XBRL company-facts (`/api/xbrl/companyfacts/CIK<cik>.json`) — the
  structured financial data — is a separate connector shape and
  intentionally out of scope here.
- Per-CIK error (404 unknown CIK, 5xx outage) is logged and skipped;
  other CIKs in the same sync still land.

## Troubleshooting

**"SEC EDGAR returned 404 for CIK=..."**
The CIK doesn't exist or has never filed. Look it up at
[sec.gov/cgi-bin/browse-edgar](https://www.sec.gov/cgi-bin/browse-edgar)
to confirm. CIKs are stable identifiers — once assigned they don't
change even when companies rename.

**"SEC EDGAR rate-limited the connection check".**
EDGAR limits each IP to 10 requests per second. The default config
(50 CIKs, one sync per 6 hours) is well below this; tight syncing or
many concurrent connectors share the same IP budget. The error
taxonomy returns `retry_after` from the rate-limit headers so retries
respect EDGAR's hint.

**My UA was rejected (HTTP 403 with a "fair access" message).**
SEC blocks clients without a contact email or URL in the UA string.
Update **HTTP User-Agent** with `Your Org (you@yourorg.com)`.

**Filings older than ~6 months are missing.**
v1 reads only the inline recent block. For older filings, follow the
links in `filings.files[]` from a raw EDGAR submissions response, or
configure a one-off connector with a higher `max_filings_per_cik_per_sync`
and accept the longer initial sync.
