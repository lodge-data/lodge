# Okta / generic OIDC

Lodge supports any OIDC-compliant identity provider through
the standard
[OpenID Connect Discovery](https://openid.net/specs/openid-connect-discovery-1_0.html)
mechanism. This guide uses Okta as the example, but the same
`.env` variables work with Keycloak, Auth0, Azure AD, Authentik,
or any other provider that publishes a
`/.well-known/openid-configuration` endpoint.

## Prerequisites

- Administrator access to your identity provider.
- A Workspace or tenant where you can create an OAuth/OIDC
  application.
- Your Lodge deployment's public URL.

## 1. Create the application in your IdP

The provider-specific steps vary, but every OIDC provider needs
the same three things:

### Okta

1. Sign in to the Okta admin dashboard.
2. Go to **Applications → Create App Integration**.
3. Choose **OIDC - OpenID Connect**, then **Web Application**.
4. Name it `Lodge`.
5. Set the **Sign-in redirect URI** to:

   ```
   https://YOUR-LODGE-HOST/api/auth/oidc/callback
   ```

6. Set the **Sign-out redirect URI** to:

   ```
   https://YOUR-LODGE-HOST/login
   ```

7. Under **Assignments**, assign the app to the users or groups
   who should be able to sign in to Lodge.
8. Click **Save**. Copy the **Client ID** and **Client secret**
   from the application's details page.
9. Find your **Okta domain** (e.g. `https://your-tenant.okta.com`)
   — this is the OIDC issuer URL.

### Keycloak

1. Create a new client in your realm with **Client type: OpenID
   Connect** and **Client authentication: On**.
2. Set the **Valid redirect URIs** to
   `https://YOUR-LODGE-HOST/api/auth/oidc/callback`.
3. Copy the client ID and the client secret from the
   **Credentials** tab.
4. The issuer URL is
   `https://your-keycloak-host/realms/your-realm`.

### Auth0

1. Create a **Regular Web Application** in the Auth0 dashboard.
2. Set **Allowed Callback URLs** to
   `https://YOUR-LODGE-HOST/api/auth/oidc/callback`.
3. Copy the **Domain**, **Client ID**, and **Client Secret** from
   the application's settings page.
4. The issuer URL is `https://your-tenant.auth0.com`.

### Azure AD (Microsoft Entra)

1. Create a Microsoft Entra app registration the same way you
   would for any OAuth integration,
   but use the OIDC redirect URI
   `https://YOUR-LODGE-HOST/api/auth/oidc/callback`
   instead of the OneDrive connector's callback.
2. The issuer URL is
   `https://login.microsoftonline.com/<tenant-id>/v2.0`.

## 2. Configure Lodge

Add these to your `.env`:

```shell
LODGE_OIDC_ENABLED=true
LODGE_OIDC_PROVIDER_URL=https://your-tenant.okta.com
LODGE_OIDC_CLIENT_ID=<paste Client ID>
LODGE_OIDC_CLIENT_SECRET=<paste Client secret>
LODGE_OIDC_REDIRECT_URI=https://YOUR-LODGE-HOST/api/auth/oidc/callback
```

Restart the api container:

```shell
docker compose restart api
```

Lodge uses the OIDC Discovery URL at
`<PROVIDER_URL>/.well-known/openid-configuration` to resolve the
authorize, token, and userinfo endpoints automatically. You do
not need to configure those individually.

## 3. Restricting who can sign in (optional)

By default Lodge accepts any user the IdP itself accepts. For
defense in depth — or when your IdP authenticates more people than
you want inside Lodge — apply one or more allowlists.

### Email-domain allowlist

Only addresses on these domains can sign in. Empty = defer to the
IdP. Case-insensitive on the domain part. Subdomains are not
implicitly included; list each one explicitly.

```shell
LODGE_OIDC_ALLOWED_EMAIL_DOMAINS=["acme.com","corp.acme.com"]
```

### Google Workspace `hd` allowlist

When you point OIDC at Google, accounts in your Workspace org
arrive with an `hd` (hosted-domain) claim; personal `@gmail.com`
accounts do not. Pin to your Workspace domain to block personal
accounts even when they pass the IdP. Fails closed if the claim
is missing.

```shell
LODGE_OIDC_ALLOWED_GOOGLE_HD=["acme.com"]
```

### Group allowlist

Only users who belong to one of these IdP groups can sign in.
Group names are case-sensitive (they're identifiers, not text).
Empty = no group restriction.

```shell
LODGE_OIDC_ALLOWED_GROUPS=["lodge-users","lodge-admins"]
```

The claim name to read groups from defaults to `groups`. Override
when your IdP uses a custom or namespaced claim:

```shell
LODGE_OIDC_GROUPS_CLAIM=https://example.com/groups
```

**Per-IdP setup:**

| IdP | Claim format | Setup |
|---|---|---|
| Okta | `groups: ["name"]` | In the app's **Sign On** tab → **Group claim type: Filter** → **groups** matches `.*` (or a regex). Allowlist uses group names. |
| Auth0 | namespaced (e.g. `https://example.com/groups`) | Add a **Post-Login Action** (Auth0 retired Rules in Nov 2024) that calls `api.idToken.setCustomClaim("https://example.com/groups", event.user.app_metadata.groups)` (or your group source). Set `LODGE_OIDC_GROUPS_CLAIM` to the same namespaced URL. |
| Azure AD | `groups: ["<uuid>"]` (object IDs) | App registration → **Token configuration** → **Add groups claim** → **Security groups**. Allowlist uses the group **object IDs** (UUIDs from Entra → Groups → Object ID), not display names. |
| Keycloak | `groups: ["/group-path"]` | Client scope → **Add mapper by configuration** → **Group Membership** → claim name `groups`, full path off (or on, then list `/path/to/group` in the allowlist). |
| Google | not emitted by default | Use the email-domain or `hd` allowlists; Google does not send group memberships in the OIDC ID token. |

Restart the api after changing any of these:

```shell
docker compose restart api
```

Configured allowlists are visible (read-only) on **Admin → Config →
Authentication**. Rejected sign-ins land in **Admin → Audit Log**
as `auth.oidc.rejected` with a structured reason.

## 4. First login

Navigate to your Lodge URL. Click **Sign in with SSO**. You
are redirected to your IdP's login page, then back to Lodge
after successful authentication.

On first login, Lodge creates a user with:

- Email from the `email` claim
- Display name from the `name` claim (or the email if `name` is
  absent)
- `auth_provider = "oidc"`
- `is_admin = false`

Promote users to admin via **Admin → Users**.

## Troubleshooting

**"Discovery document not found" or 404 on first login.**
The `LODGE_OIDC_PROVIDER_URL` is wrong. Verify it manually:

```shell
curl https://your-tenant.okta.com/.well-known/openid-configuration
```

You should see a JSON document with `issuer`, `authorization_endpoint`,
`token_endpoint`, etc. If you get a 404, the URL is wrong — check for
trailing slashes, missing `/realms/...`, or typos.

**"Invalid redirect_uri" from the IdP.**
The redirect URI in `.env` doesn't match what you registered in
the IdP. They must match exactly.

**Users sign in but are not admin.**
All OIDC users start as non-admin. An existing admin (the seeded
`admin@lodge.local` user or another promoted user) must go to
**Admin → Users** and toggle the admin flag.

**Login works but the user sees "no projects".**
OIDC users are not automatically added to any project. An admin
must either create a project and assign the user, or make the user
an admin so they can create their own projects.

## Env var reference

| Variable | Required | Default | Description |
|---|---|---|---|
| `LODGE_OIDC_ENABLED` | No | `false` | Set to `true` to enable OIDC |
| `LODGE_OIDC_PROVIDER_URL` | When enabled | — | OIDC issuer URL (must publish `/.well-known/openid-configuration`) |
| `LODGE_OIDC_CLIENT_ID` | When enabled | — | OAuth client ID from your IdP |
| `LODGE_OIDC_CLIENT_SECRET` | When enabled | — | OAuth client secret from your IdP |
| `LODGE_OIDC_REDIRECT_URI` | When enabled | — | Must match the IdP's registered redirect URI exactly |
| `LODGE_OIDC_AUTO_CREATE_USERS` | No | `true` | When `false`, only pre-provisioned users can sign in |
| `LODGE_OIDC_ALLOWED_EMAIL_DOMAINS` | No | `[]` | JSON list of allowed email domains. Empty = defer to IdP. |
| `LODGE_OIDC_ALLOWED_GOOGLE_HD` | No | `[]` | JSON list of allowed Google Workspace `hd` values. Fails closed when set. |
| `LODGE_OIDC_ALLOWED_GROUPS` | No | `[]` | JSON list of allowed IdP group names (or UUIDs for Azure AD). Fails closed when set. |
| `LODGE_OIDC_GROUPS_CLAIM` | No | `groups` | Claim name to read group memberships from |
