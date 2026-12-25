# Session & Device Management

Lodge records a visible session row per sign-in so users can see "where am I logged in" and admins can audit + force-logout specific devices. Redis revocation gates stay in place; the table is the visible counterpart.

## What's a session

One row per logical sign-in (= per refresh-token issuance). Each row captures:

- `device_label` — derived from the User-Agent string ("Chrome on macOS", "Safari on iOS", "curl", etc.)
- `ip_address` — the client IP at sign-in
- `user_agent` — full UA for the audit dashboard
- `auth_method` — what proved the most-recent factor: `password`, `totp`, `webauthn`, `refresh`
- `created_at` — when the session was minted
- `last_seen_at` — most recent access-token validate (advances on every API call)
- `revoked_at` — null until logout / admin force-logout / user revoked

The refresh-token's SHA-256 hash is the join key. We never persist the JWT itself.

Revoking a native Lodge session also retires every hosted-app credential
exchanged for that user. App credentials are not associated with an individual
native session, so revocation is conservative. Another active Lodge session
can exchange a new app credential using the user's current permissions.

## User-facing endpoints

```
GET    /auth/me/sessions                  list active sessions, current marked
DELETE /auth/me/sessions/{session_id}     revoke one session
POST   /auth/me/sessions/revoke-others    revoke all but the calling session
POST   /auth/me/sessions/revoke-all       revoke all incl. calling
```

Cross-user safety: the lookup filters by both `id` AND `user_id`, so a probe for another user's session id returns 404 (not 403).

## Admin endpoints

```
GET    /admin/users/{user_id}/sessions                  list a user's active sessions
DELETE /admin/users/{user_id}/sessions                  force-logout (revoke all)
DELETE /admin/users/{user_id}/sessions/{session_id}     revoke one session
```

The admin force-logout pairs with the existing `revoke_all_sessions_for_user` Redis helper — the per-user min-iat watermark is bumped (closes every live JWT) AND the visible rows get `revoked_at` stamps. Returns 503 when Redis is unreachable so the operator sees the failure rather than a falsely-quiet 204.

## How wiring works

| Event | What fires |
|---|---|
| `POST /auth/login` (no MFA) | `record_session(auth_method="password")` |
| `POST /auth/mfa/verify` | `record_session(auth_method="totp")` |
| `POST /auth/webauthn/login/verify` | `record_session(auth_method="webauthn")` |
| `POST /auth/refresh` | revoke old row by hash, record new row with `auth_method="refresh"` |
| `POST /auth/logout` | revoke row by hash + Redis blocklist |
| `POST /auth/me/sessions/revoke-all` | revoke ALL rows + Redis user-watermark |
| `POST /auth/me/sessions/revoke-others` | revoke all rows except the calling refresh-token's |
| `DELETE /admin/users/{id}/sessions` | revoke ALL rows + Redis user-watermark |
| `POST /auth/email-change/confirm` | revoke ALL rows + Redis user-watermark (see [email change](email-change.md)) |

## Caveats

- **Older sessions may not have rows.** A user signed in before the session-table migration ran won't appear in `/auth/me/sessions` until they sign in or refresh. The visible list shows current activity, not history.
- **Per-row revocation is best-effort.** Stamping `revoked_at` doesn't add the refresh-token to the Redis blocklist (we don't have the plaintext token from the row). The min-iat watermark is the strict gate; the row is what gives users a control surface. For tight per-row revocation, rotate the user's password.
- **Rate-limit + audit.** All session changes emit `admin.user.revoke_session(s)` audit rows so SOC2 reviewers can distinguish self-service from admin-initiated revocations via `details.reason`.

## Deployment-wide sign-out

`LODGE_AUTH_SIGNING_KEY` separates browser authentication tokens from the
application-wide `LODGE_SECRET_KEY`. When the auth key is unset, access,
refresh, MFA, and WebAuthn challenge tokens retain the legacy application key
for backward-compatible deployment. Setting a new, distinct auth key on every
API instance invalidates all previously issued authentication tokens; users
must sign in again. There is deliberately no old-key verification fallback.

Roll out code support with the auth key unset first. Then configure the same
new auth key on every API instance and complete the rollout promptly so clients
do not alternate between old-key and new-key replicas. WOPI and realtime
collaboration tokens remain on the application key, so active document and
collaboration sessions are not interrupted by this auth-only cutover.

This is auth-token containment, not rotation of `LODGE_SECRET_KEY`. It does not
re-encrypt connector credentials, rotate the audit-chain watermark signature,
or replace other application-key-derived handles. Those consumers require a
separate dual-read migration before the application key can change safely.

## Where to read more

- `backend/core/auth/sessions.py` — service helpers
- `backend/api/auth.py` — user-facing endpoints + login/refresh/logout wiring
- `backend/api/admin/sessions.py` — admin endpoints
- `backend/migrations/versions/0148_auth_sessions.py` — schema
