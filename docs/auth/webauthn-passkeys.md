# WebAuthn / Passkey MFA

Lodge supports native FIDO2 / WebAuthn second-factor authentication. Users register one or more passkeys (TouchID, FaceID, hardware keys, phone passkey sync) and any registered authenticator satisfies the MFA challenge at sign-in. Passkeys coexist with TOTP: a user can have both, the login flow advertises which methods are available, and the frontend lets the user pick.

## Why both TOTP and WebAuthn

TOTP is universal (any authenticator app works) but has known UX friction (clock skew, code entry). Passkeys are friction-less (biometric tap) but require modern browsers + an authenticator. Shipping both lets users self-select the right tradeoff.

## Login flow

```
POST /auth/login                        → 200 {tenant_id, mfa_required: true, challenge_token, available_mfa_methods: ["totp", "webauthn"]}
                                           (cookie NOT set)

# user picks webauthn:
POST /auth/webauthn/login/options       body: {challenge_token}
                                        → 200 {options, webauthn_challenge_token}

# browser hands `options` to navigator.credentials.get(...) which yields `response`

POST /auth/webauthn/login/verify        body: {mfa_challenge_token, webauthn_challenge_token, response}
                                        → 200 + access_token cookie + user identity body, including tenant_id
```

Both challenge tokens are added to the Redis revocation blocklist on a successful verify. A captured pair can't be replayed within their TTLs (5 min for the outer mfa challenge, 60s for the inner webauthn challenge).

## Registration flow

```
POST /auth/webauthn/register/options    auth-required
                                        → 200 {options, challenge_token}

# browser → navigator.credentials.create(options) → response

POST /auth/webauthn/register/verify     auth-required
                                        body: {challenge_token, friendly_name, response}
                                        → 201 {credential row}
```

The `friendly_name` is operator-supplied ("MacBook TouchID", "YubiKey 5C") so the credentials list is recognizable. Subsequent registrations from the same user-agent are filtered out by the `excludeCredentials` field in the options response — the browser refuses to register the same authenticator twice.

## Credentials management

```bash
# List the calling user's passkeys
curl -fsS -b cookies.txt <BASE>/api/auth/webauthn/credentials

# Remove one (id is the row's UUID, not the FIDO2 credential id)
curl -fsS -b cookies.txt -X DELETE <BASE>/api/auth/webauthn/credentials/$ROW_ID
```

Cross-user delete probes return **404** (not 403) so an attacker with admin access to one user can't enumerate other users' credential row ids.

## Storage

| Field | Storage |
|---|---|
| `credential_id` | Base64url-encoded FIDO2 binary id; unique per row, indexed for assertion lookup |
| `public_key` | Base64url-encoded COSE public key bytes |
| `sign_count` | Per-credential counter, advanced on every assertion. Rolling backwards is treated as a cloned-device attack (verify fails closed) |
| `aaguid` | Authenticator AAGUID (when emitted) — useful for telemetry on which authenticator types are popular |
| `friendly_name` | User-supplied label, max 128 chars |

## Stateless challenge handling

WebAuthn ceremonies need a server-side challenge that the verify step references. Instead of stashing it in a session or Redis, Lodge mints a short-lived JWT (60 seconds) that carries:

- `type=webauthn_register | webauthn_login`
- `sub=<user_id>`
- `challenge=<base64url bytes>`
- `rp_id` and `origin` (so the verify call uses the SAME values the options call did)

The JWT is signed with the same key as the access token, so a forged challenge is impossible without the secret. The verify step decodes the JWT, matches the ceremony type, and re-runs the webauthn library's verification with the embedded challenge. Single-use is enforced by the same revocation blocklist that protects MFA challenges.

## Operator notes

- **Lost all authenticators.** Same escape hatch as the lost-recovery-codes path: an admin can delete the credential rows directly via `DELETE FROM webauthn_credentials WHERE user_id = $UUID`. The user then re-enrolls on next login.
- **Custom domains.** On a verified tenant custom domain the relying party is that hostname: ceremonies there use `https://<custom domain>` as the origin and the domain as the RP id. A passkey belongs to the hostname it was registered on, so one made on the Lodge address does not work on the custom domain and the reverse (WebAuthn binds credentials to the RP id). People who use both register a passkey on each, or use TOTP. Unverified hosts never become a relying party: they fall back to `LODGE_FRONTEND_URL`.
- **OIDC users.** OIDC sign-in does NOT consult the local WebAuthn credentials — MFA delegation flows through the IdP. A user with both local and OIDC auth sees passkey only on the local sign-in path.

## Where to read more

- `backend/core/auth/webauthn_passkey.py` — ceremony helpers + JWT challenge plumbing
- `backend/api/auth_webauthn.py` — endpoints
- `backend/api/auth.py::login` — the unified MFA challenge gate (covers both TOTP and WebAuthn)
- `backend/migrations/versions/0147_webauthn_credentials.py` — schema
- `docs/auth/totp-mfa.md` — sister doc for the TOTP path
