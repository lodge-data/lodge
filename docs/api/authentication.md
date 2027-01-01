# Authentication

Lodge supports five auth methods, indexed by the use case they serve:

| Method | When | How |
|---|---|---|
| **Cookie / JWT** | Browser sessions | `POST /api/auth/login` sets `access_token` + `refresh_token` cookies |
| **API key (`exk_*`)** | Server-side scripts, CI, integrations | `Authorization: Bearer exk_...` |
| **OIDC** | Enterprise SSO from a customer IdP | `GET /api/auth/oidc/authorize` → IdP redirect → callback issues cookies |
| **SAML** | Legacy enterprise SSO | `GET /api/auth/saml/login` → IdP POST → callback issues cookies |
| **SCIM** | IdP-driven user/group provisioning | `Authorization: Bearer <scim-token>` against `/api/scim/v2/*` |

Public apps are separate from all five. Their routes under `/api/public-apps/`
take an app id or hosted link in the path and, for apps whose users sign in,
the user's JWT from the app owner's own identity provider in
`Authorization: Bearer`. That token is never read as a Lodge session or API
key, and a Lodge credential is never accepted there. See
[Public apps](public-apps.md).

Self-hosted model runners use separate `lmr_*` bearer tokens on
`/api/model-runners/*`. A token authenticates one enabled runner in one tenant;
user sessions and API keys do not authenticate these routes. Run requests also
require the lease token issued when that runner claims the run. Tenant model
compute administrators register runners, rotate tokens, and disable access in
Admin > Model Compute.

API keys can call the reviewed public operations for which they hold scopes. Browser sessions use the normal capability checks on public and internal endpoints. The MFA layers ([TOTP](../auth/totp-mfa.md), [WebAuthn](../auth/webauthn-passkeys.md)) sit on top of cookie/JWT only; API keys are pre-issued and don't go through the MFA challenge.

## Cookie / JWT (browser sessions)

```bash
# Step 1: log in. Returns either auth cookies OR an MFA challenge.
curl -fsS -c cookies.txt -X POST <BASE>/api/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"email": "alice@acme.example", "password": "..."}'
```

If the user has TOTP enrolled, the response carries `mfa_required: true` + a `challenge_token` instead of cookies — see [TOTP MFA](../auth/totp-mfa.md) for the verify step.

The response body shape:

```json
{
  "user_id": "...",
  "email": "alice@acme.example",
  "display_name": "Alice",
  "is_admin": false,
  "tenant_id": "00000000-0000-4000-8000-000000000001",
  "force_password_change": false,
  "mfa_required": false,
  "challenge_token": null,
  "available_mfa_methods": []
}
```

For admins, `tenant_id: null` means system-scoped admin. Tenant admins carry
both `is_admin: true` and their tenant id; clients must use both fields when
deciding whether to show tenant-admin or system-admin surfaces.

Managed-pipeline worker messages carry the persisted run's tenant, even when a
system administrator starts, resumes, cancels, or verifies the run. Enqueue
callers must pass `tenant_id` explicitly; `None` names a tenantless run and does
not inherit the caller's ambient organization. This keeps background file and
DataTable access in the project's storage scope.

When `available_mfa_methods` includes `"totp"` or `"webauthn"`, the frontend prompts for the second factor and posts to `/api/auth/mfa/verify` (TOTP) or `/api/auth/webauthn/login/verify` (passkey).

Subsequent requests use the cookies:

```bash
curl -fsS -b cookies.txt <BASE>/api/auth/me
```

Refresh on access-token expiry:

```bash
curl -fsS -b cookies.txt -X POST <BASE>/api/auth/refresh
```

Log out:

```bash
curl -fsS -b cookies.txt -X POST <BASE>/api/auth/logout
```

## API keys (programmatic access)

```bash
curl -fsS \
  -H "Authorization: Bearer $LODGE_API_KEY" \
  <BASE>/api/auth/me
```

Keys carry a [scope matrix](../auth/api-scopes.md) — `read:projects`, `write:documents`, `admin:tenants`, etc. Endpoints declare required scopes via `Depends(require_scopes("read:projects"))`; a key missing the scope returns 403.

Ontology projection runs, projection policies, and fact proposals can be listed for an accessible project with the corresponding project read capability. Listing those resources across a tenant requires `tenant.ontology.manage`.

API keys can be **rotated** with overlapping validity — see [Key rotation](../auth/api-key-rotation.md). The successor is issued immediately; the rotated key keeps working for a configurable grace window.

## OAuth for MCP clients

Lodge is an OAuth 2.1 authorization server for its MCP endpoint,
`/api/mcp`. Claude Code, Claude.ai and ChatGPT discover it through
`/.well-known/oauth-protected-resource/api/mcp`, register themselves, and send
the person to Lodge to approve the app. PKCE (S256) is required and redirect
URIs must match exactly.

An app can connect at the address in `LODGE_FRONTEND_URL` or at any address in
`LODGE_CORS_ORIGINS`, such as an earlier domain that still serves Lodge.
Discovery names the address the app used. For any other host it names the
`LODGE_FRONTEND_URL` address.

By default the approval covers the person's projects across their
organization. The access token the app receives is an API key named
`MCP: <app name>` with no project list: it acts as the person, reaches exactly
the projects that person can open in their organization with their
permissions, holds only the approved scopes, and expires after an hour. Under
**Advanced** the person can limit the connection to one project, and the key is
then confined to it. A person who belongs to no organization must choose a
project. The key is enforced exactly like any other API key.

The scopes offered are every scope the public API uses, including
`write:projects` and `merge:branches`. A scope never widens the person's role:
creating a project still needs the role that creates projects, and merging
still needs a role that may merge in that project. Refresh tokens rotate on
every use, and reuse of an old one revokes the connection. A refresh is
refused once the person is deactivated, leaves the organization, or the
organization is suspended, and, for a one-project connection, once the person
can no longer open the project. See
[Connect over MCP](coding-agents.md#connect-over-mcp).

## OIDC

For OIDC config, see the per-IdP guides:

- [Google Workspace](../auth/oidc-google.md)
- [Okta](../auth/oidc-okta.md)
- [Domain verification + safe rollback (per-tenant OIDC)](../admin-panel/oidc-domain-verification.md)

Once configured, users sign in via:

```
GET <BASE>/api/auth/oidc/authorize  →  IdP login  →  callback sets cookies
```

The callback applies the global allowlists (`oidc_allowed_email_domains`, `oidc_allowed_google_hd`, `oidc_allowed_groups`) plus the per-tenant `allowed_email_domains` (when configured) and the per-tenant `require_verified_domain` gate (when enabled — see [OIDC domain verification](../admin-panel/oidc-domain-verification.md)).

## SAML

`GET /api/auth/saml/login` initiates the flow; the IdP posts to the
configured ACS URL; the callback issues cookies. See the
[SAML operator guide](../auth/saml.md) for required runtime settings,
attribute mapping, and IdP setup.

## SCIM

Push-based user/group provisioning from the IdP. Bearer-token authed against `LODGE_SCIM_AUTH_TOKEN`. See [SCIM mapping](../admin-panel/scim-group-mapping.md) for the group-to-role workflow.

```bash
# IdP creates a user
curl -fsS -X POST <BASE>/api/scim/v2/Users \
  -H "Authorization: Bearer $LODGE_SCIM_AUTH_TOKEN" \
  -H 'Content-Type: application/scim+json' \
  -d '{"schemas": ["urn:ietf:params:scim:schemas:core:2.0:User"], "userName": "alice@acme.example", "active": true}'
```

## Tenant context

For admin endpoints in multi-tenant SaaS, pass `X-Tenant-Id`:

```bash
curl -fsS \
  -H "Authorization: Bearer $LODGE_API_KEY" \
  -H "X-Tenant-Id: $TENANT_ID" \
  <BASE>/api/admin/users
```

Non-admin endpoints derive the tenant from the calling user's home tenant. Admin endpoints honor the header so an admin can act on behalf of any tenant.

## Realtime collaboration on project branches

Realtime sessions bind the collaboration document, project branch, and schema
version into a signed token. The sidecar restores that signed branch for document
lookups during authentication, connection admission, load, and store; it does not
rely on the browser's branch header. Resource accounting remains deployment- and
tenant-scoped. Tokens for a different branch or document version are rejected.

Spreadsheet source-row links wait for the synchronized editor before selecting
the cited row. A connection failure appears in the workspace; **Reload
spreadsheet** opens a new realtime session and retries the load.

## Where to read more

- [API scopes](../auth/api-scopes.md) — vocabulary and runtime gate
- [Key rotation](../auth/api-key-rotation.md) — overlapping validity workflow
- [TOTP MFA](../auth/totp-mfa.md), [WebAuthn](../auth/webauthn-passkeys.md) — second factor flows
- [Session management](../auth/session-management.md) — visible session list + force-logout
