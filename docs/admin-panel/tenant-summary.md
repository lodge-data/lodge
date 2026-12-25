# Tenant Summary (Usage / Quota / Billing)

The unified per-tenant view at `/admin/tenant-summary` combines the usage dashboard, quota rules, and billing slice for one selected tenant. Operators land here to answer "is this tenant approaching their cap, and what does that translate to in this month's billing?" without paging through three separate admin routes.

## What's on the page

Header counts:

- **Quotas** — `OK` when nothing's exceeded; otherwise the count of metrics over their limit, plus how many are ≥80% (the warning band).
- **Usage events** — sum of every COUNTER metric in the current monthly window.
- **Billing rows** — count of rows in this period's billing slice for this tenant.

### Usage dashboard

Calls `GET /api/admin/tenant-usage/{tenant_id}?period=monthly`. Renders one row per canonical metric with a value column and a quota progress bar. The bar:

- Green: under 80% of limit
- Yellow: 80–99%
- Red: at or over 100% (`exceeded=true` from the usage endpoint)

Metrics with no quota show `—` in the quota column.

`external_provider_requests` counts uncached query items submitted to managed
providers, including Azure Maps geocoding. It is attributed to the originating
tenant and project. This is an operational usage count, not a calculated USD
charge; use the provider invoice as the authority for free-tier application,
retry treatment, and final cost.

### Quota rules

Calls `GET /api/admin/tenant-quotas?tenant_id={tenant_id}`. Lists the configured `(metric, period, limit)` rows the admin endpoints maintain. "Edit quota rules" link jumps to `/admin/tenant-quotas` for write operations.

When the tenant has no quotas configured, the section explains that limits fall back to instance defaults (when set).

### Billing slice

Calls `GET /api/admin/billing-reports?tenant_id={tenant_id}`. Lists the per-metric rollup for the current period scoped to one tenant. Metrics with no billable usage in the window are intentionally excluded — billing is consumption-shaped, not enumeration-shaped.

The cross-tenant report without the `tenant_id` filter remains the canonical "every tenant × every metric" view; this section is the per-tenant pivot.

## Why a unified page

The three existing pages (`/admin/tenant-usage`, `/admin/tenant-quotas`, `/admin/billing-reports`) each answer one question well, but operators investigating a specific tenant pivot between all three:

1. "Is tenant X approaching a cap?" → usage dashboard
2. "What's their cap?" → quota rules
3. "What does that translate to in billing?" → billing report

The summary page collapses the pivot into one page so the cause-and-effect chain is visible in a glance.

## Endpoints

| | | |
|---|---|---|
| Usage | `GET /api/admin/tenant-usage/{tenant_id}` | Tenant-scoped usage dashboard |
| Quota rules | `GET /api/admin/tenant-quotas?tenant_id=...` | Tenant-scoped quota rules |
| Billing | `GET /api/admin/billing-reports?tenant_id=...` | Tenant-scoped billing slice; falls back to cross-tenant when omitted |

All admin-only.

## Cross-links

The summary page deep-links each section to its full-featured counterpart:

- "Open full usage dashboard" → `/admin/tenant-usage`
- "Edit quota rules" → `/admin/tenant-quotas`
- "Cross-tenant billing report" → `/admin/billing-reports`

## Where to read more

- `frontend/src/modules/enterprise/admin/AdminTenantSummary.tsx` — the unified page
- `backend/enterprise/api/admin_billing_reports.py` — `tenant_id` filter param
- `backend/enterprise/metering/billing_reports.py::generate_billing_report` — the helper that takes the optional filter
- `backend/tests/integration/access/test_billing_reports_per_tenant.py` — pins the filter contract
- [`docs/admin-panel/audit-and-logs.md`](audit-and-logs.md) — for `usage_events` and event-stream details

## Export your data

An organization's own administrators (the reserved `tenant.administer`
capability) see an **Export your data** section on this page, at
`/admin/billing-usage#data-export`. It downloads everything the organization
stores in Lodge without asking Lodge staff. The **Delete organization** dialog
links here with **Export your data first**, which closes the dialog and moves
to this section.

- **Start export** queues a background job. Only one export runs per
  organization at a time; starting again returns the running one. The page
  shows the stage and a progress bar, and **Cancel export** stops it.
- The worker writes one ZIP with `manifest.json` (tables, row counts, file
  counts, generation time, and every column withheld per table), one
  `tables/<table>.jsonl` per organization table with every row and no cap,
  `data/<table id>.jsonl` for each data table at its current version, the
  original uploaded files under `files/`, `files.jsonl` (path, size and
  SHA-256 of each file) and `unreadable.jsonl` (each stored item that could
  not be read, with the reason). The archive is streamed to a scratch file and
  then to object storage, so it is never held in memory.
- Passwords, API key hashes, webhook secrets, alert channel tokens, single
  sign-on client secrets, connector and OAuth credentials and every other
  credential column are never exported. A new column whose name looks like a
  credential is withheld until it is classified in
  `backend/modules/tenants/data_export_contents.py`, and a contract test fails
  until it is.
- When DLP scanning is on, row data is scanned as it is written and the
  `dlp.scan` audit event is recorded. In block mode a finding stops the export
  with a reason the administrator can read.
- When it is ready, the requesting administrator gets an email. **Download**
  issues a five-minute signed link for that administrator. Like every signed
  download link it works for whoever holds it during those five minutes, so
  the email never contains one: it links to this page instead. Redeeming the
  link re-checks that the administrator still administers the organization
  and that the export has not expired, so it stops working the moment either
  changes.
- Exports can be downloaded for seven days, then the archive is deleted. The
  archive is admitted past the organization's own storage allowance, so an
  organization that has filled its storage can still take its data out.
  The deployment's own capacity still applies. The archive is counted in the
  organization's storage use until it is deleted, so storage use rises by the
  archive's size and drops back when it expires. Only the newest finished
  export is kept: when an export finishes, the organization's earlier archive
  expires at once, so repeated exports never accumulate storage. The page
  lists at most the 50 most recent exports.
- Requesting, cancelling and downloading are recorded in the audit log as
  `tenant.data_export.requested`, `tenant.data_export.cancelled` and
  `tenant.data_export.downloaded`.

| | | |
|---|---|---|
| List | `GET /api/admin/data-exports` | The caller's own organization's exports, newest first |
| Start | `POST /api/admin/data-exports` | Starts an export, or returns the running one |
| Cancel | `POST /api/admin/data-exports/{export_id}/cancel` | Stops a queued or running export |
| Download link | `POST /api/admin/data-exports/{export_id}/download-link` | A five-minute signed link for a ready export |
| Download | `GET /api/data-export-downloads/{token}` | Streams the archive |

No route takes an organization id: the organization always comes from the
signed-in administrator, so another organization's export is a 404.
