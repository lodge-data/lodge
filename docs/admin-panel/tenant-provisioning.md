# Tenant Provisioning Runbook

Lodge tenants are the unit of multi-org isolation. Provisioning a new tenant is a multi-step workflow — `create_tenant` (the model row) is only the first step. This runbook walks through the full setup, the verification gate after each step, and the post-provisioning health check that surfaces remaining gaps.

> If you only operate Lodge for a single org, you don't need this page. The seeded default tenant covers your install. This page is for SaaS-style deployments where each customer gets their own isolated tenant.

## Workflow at a glance

1. **Create the tenant row** — `POST /api/admin/tenants`
2. **Configure branding** — `PUT /api/admin/tenant/branding` (logo, display name, colors, default locale)
3. **Configure auth** — either OIDC (`POST /api/admin/tenant/oidc-config`) or document the local-auth fallback decision
4. **Optional: bind a custom domain** — `POST /api/admin/tenant/domains`
5. **Create the first project** — `POST /api/projects` with `tenant_id` set
6. **Add an admin member** — `POST /api/projects/{project_id}/members` with role=admin
7. **Health check** — `GET /api/admin/tenants/{tenant_id}/health` returns the aggregate report

Steps 2–6 can land in any order; step 7 surfaces which ones haven't landed yet.

## One-shot bootstrap

For a fresh tenant where you have all the inputs ready, the orchestrator bundles steps 1–6 plus a final health snapshot into a single call:

```bash
curl -fsS -b cookies.txt \
  -X POST <BASE>/api/admin/tenants/onboard \
  -H 'Content-Type: application/json' \
  -d '{
    "name": "Acme Research",
    "slug": "acme",
    "display_name": "Acme Research Group",
    "admin": {
      "email": "first.admin@acme.example",
      "display_name": "Jane Admin",
      "password": "<bootstrap-password>"
    },
    "project": {"name": "Initial study"},
    "branding": {
      "display_name": "Acme Research Group",
      "logo_url": "https://cdn.acme.example/logo.svg",
      "primary_color": "#0ea5e9"
    },
    "oidc": {
      "provider_url": "https://idp.acme.example",
      "client_id": "<client-id>",
      "client_secret": "<client-secret>",
      "allowed_email_domains": "acme.example",
      "enabled": true
    }
  }'
```

The response is HTTP 201 with a per-step status array plus the embedded health report:

```json
{
  "tenant_id": "...",
  "steps": [
    {"name": "tenant",      "status": "ok",      "detail": "Created tenant ..."},
    {"name": "admin_user",  "status": "ok",      "detail": "Created user ..."},
    {"name": "project",     "status": "ok",      "detail": "Created project ..."},
    {"name": "branding",    "status": "ok",      "detail": "Branding applied."},
    {"name": "oidc",        "status": "ok",      "detail": "OIDC configured ..."}
  ],
  "health": { "overall": "ok", "checks": [...] }
}
```

Notes:

- The tenant + admin_user + project steps form a single core transaction. If the admin or project step fails, the tenant flush is rolled back so the slug is freed for a clean retry. Branding and OIDC commit independently — a failure on either does **not** roll the tenant back; the operator retries those individually.
- The orchestrator refuses to reuse a User row that already exists with the requested admin email — that user may belong to another tenant via existing project memberships, and silently re-binding without consent would be a cross-tenant authorization side-channel. The admin_user step returns `status="failed"` with a clear "already exists" detail in that case. Operators that genuinely want to bind an existing user must use the manual flow below (Step 6).
- All sub-objects (`admin`, `project`, `branding`, `oidc`) are optional. Omitting `oidc` leaves the tenant on local-auth (the health report will warn). Omitting `admin` skips both the admin user and the initial project (the project step needs an owner).
- `oidc.scopes` and `oidc.allowed_email_domains` are wire-shape strings (space-separated and comma-separated, respectively), matching the underlying tenant OIDC payload — omit them to take the model defaults.
- A duplicate slug returns HTTP 409 before any step runs; the response body includes the slug that conflicted.
- Error details surfaced in the `steps[].detail` field are caller-safe labels (the exception class name, or a sanitized message). The full exception including any DB-level diagnostics is logged server-side via the orchestrator's logger.

If you need finer control (for example, creating the tenant now and binding OIDC after the customer's IdP team is ready), use the step-by-step flow below instead.

## Step 1 — Create the tenant row

```bash
curl -fsS -b cookies.txt \
  -X POST <BASE>/api/admin/tenants \
  -H 'Content-Type: application/json' \
  -d '{"name": "Acme Research", "slug": "acme", "display_name": "Acme Research Group"}'
```

**Verify**: response is HTTP 201 with the tenant's `id`. The slug is unique per non-deleted tenant; a 409 means the slug is taken (rotate the slug, the soft-delete tombstone of an old tenant blocks re-use).

## Step 2 — Configure branding

```bash
curl -fsS -b cookies.txt \
  -H "X-Tenant-Id: $TENANT_ID" \
  -X PUT <BASE>/api/admin/tenant/branding \
  -H 'Content-Type: application/json' \
  -d '{
    "display_name": "Acme Research Group",
    "logo_url": "https://cdn.acme.example/logo.svg",
    "primary_color": "#0ea5e9",
    "accent_color": "#22d3ee",
    "default_locale": "en",
    "default_theme": "dark",
    "support_email": "ops@acme.example"
  }'
```

**Verify**: subsequent embed/share landing pages render with the tenant
logo and display name.

If you skip this step, embeds fall back to neutral Lodge defaults — which is fine for internal-use tenants but visible to external publication readers.

## Step 3 — Configure auth

### Option A: OIDC (preferred for SaaS)

```bash
curl -fsS -b cookies.txt \
  -X POST <BASE>/api/admin/tenant/oidc-config \
  -H 'Content-Type: application/json' \
  -d "{
    \"tenant_id\": \"$TENANT_ID\",
    \"provider_url\": \"https://idp.acme.example\",
    \"client_id\": \"$CLIENT_ID\",
    \"client_secret\": \"$CLIENT_SECRET\",
    \"enabled\": true,
    \"allowed_email_domains\": [\"acme.example\"]
  }"
```

Use the per-provider guides under [`auth/`](../auth/) for the IdP side (Google Workspace, Okta, generic OIDC).

### Option B: local-auth fallback

If the tenant explicitly does not want SSO (for example, a small lab with no IdP), document the decision in the tenant's settings notes — the health check below will warn that no OIDC is configured. That warning is informational, not a fail; an explicit "we use local-auth" annotation closes it for future operators reviewing the report.

## Step 4 — Optional: custom domain

```bash
curl -fsS -b cookies.txt \
  -X POST <BASE>/api/admin/tenant/domains \
  -H "X-Tenant-Id: $TENANT_ID" \
  -H 'Content-Type: application/json' \
  -d '{"domain": "lodge.acme.example"}'
```

The response names the TXT record (`verification_record_name`, holding
`verification_token`) and the CNAME target (`routing_target`) the customer
publishes. Once the TXT record is live, `POST
<BASE>/api/admin/tenant/domains/<id>/verify` checks it. A domain drives
tenant-aware host routing only after it is verified; until then the tenant
lives on the shared `lodge.example.com` domain. See
[`custom-domains.md`](custom-domains.md) for what a verified domain does and
how it opens an app directly.

> **OIDC email-domain verification** — distinct from custom-domain DNS, but uses the same TXT-record idea. Per-tenant OIDC sign-in optionally gates on a verified `allowed_email_domains` set. See [`oidc-domain-verification.md`](oidc-domain-verification.md) for the workflow.

## Step 5 — Create the first project

Projects derive their `tenant_id` from the create call. The tenant-binding invariant is that **child rows derive tenant_id from parent**, so getting the project's tenant_id right at create time means every downstream document, datatable, etc. inherits the binding correctly.

```bash
curl -fsS -b cookies.txt \
  -X POST <BASE>/api/projects \
  -H 'Content-Type: application/json' \
  -d "{\"name\": \"Initial study\", \"tenant_id\": \"$TENANT_ID\"}"
```

## Step 6 — Add an admin member

Without an admin member, the tenant has no self-service administrative reach. Ops requests will pile up because the customer can't promote their own first user.

```bash
curl -fsS -b cookies.txt \
  -X POST <BASE>/api/projects/$PROJECT_ID/members \
  -H 'Content-Type: application/json' \
  -d "{\"user_id\": \"$USER_ID\", \"role\": \"admin\"}"
```

If the customer's first admin user doesn't exist yet, create them via `POST /api/admin/users` first (or via their first OIDC login if SSO is configured per Step 3 — Option A).

## Step 7 — Health check

```bash
curl -fsS -b cookies.txt \
  <BASE>/api/admin/tenants/$TENANT_ID/health \
  | python3 -m json.tool
```

The response is structured:

```json
{
  "tenant_id": "...",
  "overall": "ok | warn | fail",
  "checks": [
    {"name": "status",            "status": "ok",   "message": "Status=active."},
    {"name": "settings",          "status": "ok",   "message": "settings_json validates against TenantSettings."},
    {"name": "branding",          "status": "ok",   "message": "Branding configured (logo and/or display name set)."},
    {"name": "auth",              "status": "ok",   "message": "OIDC enabled (provider='https://idp.acme.example')."},
    {"name": "projects",          "status": "ok",   "message": "1 project(s)."},
    {"name": "admin_membership",  "status": "ok",   "message": "1 admin member(s) across tenant projects."}
  ]
}
```

`overall` is the worst-of:

- **`fail`** — the tenant is structurally broken; the next operator action needs to fix this before further setup is meaningful.
- **`warn`** — the tenant is functional but a setup step is incomplete. Each warning carries the API endpoint to call to address it.
- **`ok`** — provisioning landed cleanly.

### What each check verifies

| Check | What it confirms | Failure modes surfaced |
|---|---|---|
| `status` | Tenant is `active` (not soft-deleted, not suspended) | `fail` if deleted; `warn` if suspended |
| `settings` | `settings_json` round-trips through `TenantSettings.model_validate` | `fail` on shape drift (hand-edited JSONB with bad keys) |
| `branding` | Logo or display name is set | `warn` when the tenant ships under neutral Lodge branding |
| `auth` | OIDC config exists and is enabled | `warn` for local-auth-only tenants (intentional — operators acknowledge this) |
| `projects` | At least one project bound to the tenant | `warn` when onboarding stopped halfway |
| `admin_membership` | At least one ProjectMember has role=admin in some project | `warn` when no one can administer the tenant from inside it |

The health endpoint is **read-only**: a finding does NOT auto-fix anything. The operator decides which remediation runbook to follow based on the report. This is intentional — an automated remediation that fired without operator review would breach the principle that tenant-state changes need operator intent.

> **Monitoring scripts**: the endpoint returns HTTP 200 even when `overall=fail` (including the unknown-tenant case, which surfaces as `checks: [{name: "exists", status: "fail"}]`). This preserves the structured-report shape for callers that want to ingest it. A monitoring probe that wants to alert on broken tenants must inspect `body.overall`, not the HTTP status alone — `status_code == 200` is necessary but not sufficient.

## Cross-tenant safety notes

- The `slug` is enforced unique per non-deleted tenant, but soft-deleted tombstones still occupy the slug. To re-use a slug from a tombstoned tenant, hard-delete first via the lifecycle endpoint (admin-only) — but only after confirming the tombstone's data has been exported or is genuinely abandoned.
- The branding `support_email` is the one field that does NOT flow into anonymous embed/share payloads (per J08 design — anti-phishing) — it stays internal to the admin surface.
- A custom domain is trusted only after its DNS TXT challenge verifies, and
  a failed re-check stops trusting it. On a verified domain only the tenant's
  own principals are admitted, on every request.

## Where to read more

- [`docs/admin-panel/users-and-projects.md`](users-and-projects.md) — the admin UI walkthroughs for each step's UI surface
- [`docs/auth/`](../auth/) — per-IdP OIDC setup guides
- [`docs/admin-panel/audit-and-logs.md`](audit-and-logs.md) — every step above emits an audit row; the audit log is the canonical record of provisioning history
- The matching backend health module is at `backend/modules/tenants/health.py`; the endpoint is `backend/enterprise/api/admin_tenants/core.py::tenant_health_endpoint`
- The one-shot bootstrap orchestrator is at `backend/modules/tenants/onboarding.py`; the endpoint is `backend/enterprise/api/admin_tenants/core.py::onboard_tenant_endpoint`
