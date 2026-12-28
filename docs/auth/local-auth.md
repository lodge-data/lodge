# Local email + password authentication

Local auth is the fallback for deployments where OIDC is not set
up (yet), for break-glass admin access, and for development. It
stores bcrypt-hashed passwords in the `users` table and issues
httpOnly session cookies on login.

## When to use it

- **First boot** — before OIDC is configured. The seed script
  creates `admin@lodge.local` and prints a random password so you
  can log in immediately.
- **Break-glass** — if your IdP is down, a local admin can still
  sign in and operate the deployment.
- **Development** — the dev compose disables OIDC by default and
  uses the seeded local admin.

In production, enable OIDC alongside local auth. Lodge shows
both the SSO button and the email/password form when OIDC is
enabled but local users also exist. This is the recommended
setup for break-glass.

## The seed user

The seed script (`python -m backend.scripts.seeds.seed`) creates:

| Field | Value |
|---|---|
| Email | `admin@lodge.local` |
| Password | Random, printed by the script, unless you set `LODGE_SEED_ADMIN_PASSWORD` |
| Display name | Admin |
| Admin | Yes |
| Auth provider | `local` |

The password is shown only once. It is intended for first-boot
access, so change it after you sign in.

Signed-in local users can change their password from `/change-password`,
backed by `POST /api/auth/change-password`. Users flagged for forced
password change are sent there after login. Use the database reset in
[Troubleshooting](#troubleshooting) only when no valid local session can
complete the normal change-password flow.

## Forgot your password or missed the setup email?

On the sign-in page, select **Forgot password?** and enter your organization
email address. This also works after a first-time setup link expires. Lodge
returns the same response for every address. Check your inbox for a single-use
link valid for one hour. After choosing a password, sign in again with your
usual second factor if required.

Recovery requires a configured Resend sender and a public frontend URL. It
applies to active local organization accounts on deployments using password
authentication. System administrators and external identity accounts use
their existing recovery procedures. Requests are limited by address and IP.
Requesting a reset preserves pending invitations. Completing one invalidates
other password links and revokes previous sessions.

## Creating additional local users

Local users can be created via the admin API:

```shell
curl -X POST https://YOUR-LODGE-HOST/api/admin/users \
  -H "Cookie: <your admin session cookie>" \
  -H "Content-Type: application/json" \
  -d '{
    "email": "operator@acme.com",
    "display_name": "Jane Operator",
    "password": "initial-password-they-should-change",
    "is_admin": false
  }'
```

The user can then sign in with the email/password form on the
login page.

## Disabling local auth

If you want OIDC-only (no email/password form on the login page),
there is no explicit disable switch — instead, just don't create
local users. The login page shows the password form only when the
backend detects that local-auth users exist. If every user in the
database has `auth_provider = "oidc"`, the form is hidden and only
the SSO button appears.

> **Keep at least one local admin for break-glass.** If your IdP
> goes down and you have no local admin, you cannot sign in to
> Lodge at all. The seed user exists precisely for this case —
> keep it alive (with a strong password) as your disaster-recovery
> backdoor.

## Security notes

- Passwords are hashed with bcrypt (work factor 12) and require at least
  12 characters with mixed character types (at least three of uppercase,
  lowercase, number, and symbol; or a 16+ character passphrase with at
  least two character types).
- Sessions are httpOnly, Secure, SameSite=Strict cookies by default. The
  `LODGE_COOKIE_SECURE` env var controls the Secure flag —
  set to `false` only for local development over HTTP.
- Login, MFA verification, and password-reset endpoints are rate-limited
  both in the API (`10` attempts per minute per IP) and in the bundled
  nginx config (`auth_login_limit` in `nginx/auth-rate-limit.conf`).
- Set `LODGE_ADMIN_REQUIRE_MFA=true` in production to require all
  local-auth administrators to enroll TOTP MFA or a WebAuthn passkey
  before accessing non-auth API routes.

## Troubleshooting

**"Invalid credentials" when signing in with the seeded user.**
The password was changed (good) or the seed script was re-run
against a database where the user already exists with a different
password (the seed is idempotent and does not overwrite). If you
forgot the password, reset it via the database:

```shell
docker compose exec api python -c "
from backend.core.auth.local import hash_password
print(hash_password('new-temporary-password'))
"
# Copy the output hash, then:
docker compose exec db psql -U lodge -d lodge -c \
  "UPDATE users SET hashed_password = '<paste hash>' WHERE email = 'admin@lodge.local';"
```

Then sign in with `new-temporary-password` and change it again from
`/change-password` or via `POST /api/auth/change-password`.

**Login works but the session expires immediately.**
Check that `LODGE_COOKIE_SECURE=true` matches your deployment:
if you are running over HTTP (no TLS), the browser silently drops
cookies with the Secure flag. Either set up TLS or set
`LODGE_COOKIE_SECURE=false` (development only).
