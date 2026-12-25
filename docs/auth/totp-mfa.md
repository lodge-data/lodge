# Native TOTP MFA for Local-Auth Users

Lodge supports RFC 6238 TOTP multi-factor auth for users who sign in with email + password. The OIDC path delegates MFA to the IdP via `oidc_require_mfa`. Users self-enroll, present a 6-digit code from any standard authenticator app (Google Authenticator, 1Password, Authy, Bitwarden, etc.), and can fall back to one of ten single-use recovery codes if they lose the device.

## How it works

```
POST /auth/login            → 200 {tenant_id, mfa_required: true, challenge_token: "..."}  (cookie NOT set)
POST /auth/mfa/verify       → 200 + access_token cookie
                              body: {challenge_token, code}
```

A user who has confirmed MFA enrolled gets the challenge response on every login. The challenge token is a short-lived (5 min) JWT carrying just the user id and a `token_type=mfa_challenge` marker — it can NEVER be used as an access token; the access-token validator rejects anything whose `token_type` doesn't match.

## Enrollment workflow

```bash
# 1. Authenticated user starts enrollment
curl -fsS -b cookies.txt -X POST <BASE>/api/auth/mfa/setup
```

Response (one-time view; never shown again):

```json
{
  "secret": "JBSWY3DPEHPK3PXP...",
  "provisioning_uri": "otpauth://totp/lodge.example.com:alice@acme.com?secret=...&issuer=lodge.example.com",
  "recovery_codes": ["AB23CD45EF", "GH67JK89LM", ...]
}
```

The user pastes `provisioning_uri` into a QR code generator (or the frontend renders it inline) and scans it with their authenticator. They then submit the first 6-digit code:

```bash
curl -fsS -b cookies.txt -X POST <BASE>/api/auth/mfa/confirm \
  -H 'Content-Type: application/json' \
  -d '{"code": "123456"}'
```

A `204 No Content` confirms enrollment. Subsequent logins now require the challenge step.

## Login challenge

When `POST /auth/login` returns `{"mfa_required": true, "challenge_token": "..."}`, the frontend prompts for the code and submits:

```bash
curl -fsS -X POST <BASE>/api/auth/mfa/verify \
  -H 'Content-Type: application/json' \
  -d '{"challenge_token": "<from-login>", "code": "123456"}'
```

A successful response returns the auth cookie pair and the same user identity shape `/auth/login` would have returned without MFA, including `tenant_id`. Failures return 401 with a structured audit row:

| `event_type` | `reason` | meaning |
|---|---|---|
| `mfa.verify.failure` | `invalid_challenge_token` | Challenge expired or malformed; the user needs to log in again |
| `mfa.verify.failure` | `invalid_code` | Wrong 6-digit code or invalid recovery code |

Recovery codes are accepted on the same endpoint — the verify path tries TOTP first (length 6, all digits) then falls back to bcrypt scanning the recovery list. A successful recovery-code verify removes the consumed code (single use); the user's `status` reflects the new `recovery_codes_remaining` count.

## Disabling MFA

Disabling requires both the user's current password AND a valid TOTP/recovery code. This dual-factor proof is intentional: a stolen browser session alone cannot disarm MFA, and an attacker who has stolen the device alone cannot either.

```bash
curl -fsS -b cookies.txt -X DELETE <BASE>/api/auth/mfa \
  -H 'Content-Type: application/json' \
  -d '{"password": "...", "code": "123456"}'
```

Both miss paths emit `mfa.disable.failure` audit rows with structured reasons (`invalid_password`, `invalid_code`).

## Storage

| Field | Storage |
|---|---|
| TOTP secret | Fernet-encrypted via the connector crypto key (same key family as OIDC client-secret ciphertext) |
| Recovery codes | Bcrypt-hashed individually; the JSONB list shrinks as codes are consumed |
| `confirmed_at` | NULL during in-flight enrollment (login gate ignores those rows); stamped on the first successful TOTP verification |
| `last_used_at` | Updated on every successful verify (audit aid for tracing compromised accounts) |

## Operator notes

- **Lost device, no recovery codes.** The admin's escape hatch is to delete the row directly: `DELETE FROM mfa_credentials WHERE user_id = $UUID`. There is no admin API for this; ad-hoc DB access is intentional because impersonation-by-admin is the highest-privilege path Lodge has.
- **Re-enrollment.** A user with a CONFIRMED credential cannot re-run setup — they must DELETE first. An UNCONFIRMED credential (operator scanned a QR but never confirmed) can be replaced by re-running setup. This avoids the operator landing in a state where the row's secret doesn't match what they currently have in their authenticator.
- **OIDC users.** OIDC sign-in does NOT consult the local TOTP credential — MFA delegation flows through the IdP via the existing `oidc_require_mfa` (AMR-claim) gate. A user with both local and OIDC auth will see TOTP only on the local sign-in path.

## Where to read more

- `backend/core/auth/totp.py` — secret generation, verification, recovery codes
- `backend/api/auth_mfa.py` — endpoints
- `backend/api/auth.py::login` — the MFA challenge branch in the login flow
- `backend/migrations/versions/0146_mfa_credentials.py` — schema
