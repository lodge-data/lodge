# SCIM 2.0 provisioning

Lodge implements the [SCIM 2.0](https://datatracker.ietf.org/doc/html/rfc7643)
protocol so an enterprise IdP (Okta, Azure AD, OneLogin, etc.) can
push user lifecycle changes — create, deactivate, delete — instead of
waiting for the user to attempt sign-in.

This complements the OIDC sign-in flow: OIDC handles
authentication, SCIM handles lifecycle. An org may use both, either
alone, or neither.

## Scope

The "minimum viable enterprise" subset:

- `Users` resource: `GET / POST / PATCH / DELETE` + `GET /Users/{id}`
- `Groups` resource: `GET / POST / PATCH / DELETE` for IdP-pushed group
  snapshots and membership updates
- `ServiceProviderConfig` discovery
- Bearer-token auth via `LODGE_SCIM_AUTH_TOKEN`
- `userName eq "..."` filter on list-users (Okta + Azure AD use this
  for dedup)
- SCIM group-to-role mappings managed through the admin SCIM mapping API;
  see [SCIM Group-to-Role Mapping](../admin-panel/scim-group-mapping.md).

Unsupported SCIM endpoints:

- `PUT /Users/{id}` — most IdPs use PATCH; PUT is rarely needed.
- `Schemas` / `ResourceTypes` discovery — Okta works without these.

## Configuration

```shell
# Long random value; same value on both sides.
LODGE_SCIM_AUTH_TOKEN=$(openssl rand -hex 32)
```

When unset, every `/api/scim/v2/*` endpoint returns **HTTP 503**.
This means SCIM is opt-in: an unconfigured deployment doesn't even
advertise the surface.

Restart the api container after setting:

```shell
docker compose restart api
```

## Connecting an IdP

| IdP | Setup |
|---|---|
| Okta | Applications → your app → Provisioning tab → "Configure API integration" → SCIM URL: `https://YOUR-LODGE-HOST/api/scim/v2`, Token: paste the env var value. Enable "Create Users", "Update User Attributes", "Deactivate Users". |
| Azure AD | Enterprise applications → your app → Provisioning → Tenant URL: `https://YOUR-LODGE-HOST/api/scim/v2`, Secret Token: paste the env var value. |
| OneLogin | Apps → your app → Provisioning → Authentication: Bearer Token, Endpoint: `https://YOUR-LODGE-HOST/api/scim/v2`, API Token: paste the env var value. |

## What lifecycle events look like

When the IdP creates a user (`POST /Users`):

- A `User` row is provisioned with `auth_provider="oidc"`, `is_active=true`,
  `is_admin=false`. Use SCIM group-to-role mappings for ongoing group-based
  admin and project-role grants.
- An `admin.invitation`-style audit event lands as
  `scim.user.create` with `actor_email="scim"` for filtering.

When the IdP deactivates a user (`PATCH active=false` or `DELETE`):

- `is_active` flips to `false` on the row.
- The user's existing JWTs die at the next request (the validate
  path checks `is_active`).
- The row is preserved for audit. Re-activation is a `PATCH active=true`.

Idempotent re-create: a `POST /Users` for an email that already exists
returns the existing row with **HTTP 200** instead of 409. This keeps
the IdP's retry-after-timeout behavior safe.

## Audit visibility

Every SCIM mutation lands in `/admin/audit` under the **Auth admin
actions** quick-filter category, with `actor_email="scim"` so you can
distinguish IdP-driven changes from human-admin clicks. The
"Auth admin actions" filter category includes `scim.user.create`,
`scim.user.upsert`, `scim.user.patch`, and `scim.user.deactivate`.

## Env var reference

| Variable | Required | Default | Description |
|---|---|---|---|
| `LODGE_SCIM_AUTH_TOKEN` | When SCIM is desired | empty | Bearer token. Empty disables SCIM (503 on every request). |
