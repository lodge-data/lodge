# OIDC Email-Domain Verification & Safe Rollback

Lodge hardens per-tenant OIDC in two ways:

1. **Email-domain verification.** The `allowed_email_domains` field on a tenant's OIDC config can require DNS-TXT proof of ownership before each domain entry counts.
2. **Safe rollback.** Every OIDC config mutation now writes a snapshot to `tenant_oidc_config_revisions` and emits a `tenant_oidc.<verb>` audit event. Operators can restore any prior snapshot in one call instead of editing the row by hand.

> Both pieces apply only to **per-tenant** OIDC. Global-OIDC deployments (single-org installs) are unchanged.

## Domain verification workflow

Step 1. Configure the OIDC row with the email domains the tenant accepts:

```bash
curl -fsS -b cookies.txt \
  -H "X-Tenant-Id: $TENANT_ID" \
  -X PUT <BASE>/api/admin/tenant/oidc-config \
  -H 'Content-Type: application/json' \
  -d '{
    "provider_url": "https://idp.acme.example",
    "client_id": "...",
    "client_secret": "...",
    "allowed_email_domains": "acme.example, partner.example",
    "require_verified_domain": false,
    "enabled": true
  }'
```

`require_verified_domain` defaults to **false** so existing tenants whose `allowed_email_domains` was populated before verification existed are NOT locked out. You enable it later, after the verification rows are green.

Step 2. List the verification rows. The endpoint auto-proposes a pending row for each domain entry that doesn't have one yet:

```bash
curl -fsS -b cookies.txt -H "X-Tenant-Id: $TENANT_ID" \
  <BASE>/api/admin/tenant/oidc-config/domains \
  | python3 -m json.tool
```

```json
[
  {
    "domain": "acme.example",
    "status": "pending",
    "challenge_record_name": "_lodge-verify.acme.example",
    "challenge_record_value": "lodge-verify-AbCd1234...",
    "verified_at": null,
    "last_error": null
  },
  ...
]
```

Step 3. Publish the TXT record at the operator's DNS provider. The record's name is `challenge_record_name` and the value is `challenge_record_value`. You do not have to delete the record after verification — keeping it is harmless and lets re-checks pass without operator intervention.

Step 4. Run the verify endpoint:

```bash
curl -fsS -b cookies.txt -X POST -H "X-Tenant-Id: $TENANT_ID" \
  <BASE>/api/admin/tenant/oidc-config/domains/acme.example/verify
```

On success the row flips to `status: "verified"` with `verified_at` stamped. On failure the row is `status: "failed"` and `last_error` carries one of:

| `last_error` | meaning |
|---|---|
| `NXDOMAIN` | The challenge FQDN doesn't exist (record not published or DNS not propagated yet) |
| `NoAnswer` | The FQDN exists but no TXT records are returned |
| `Timeout` | DNS resolver timed out (5s deadline) |
| `TokenMismatch` | TXT record exists but the value doesn't match the challenge token |

Re-running `/verify` re-resolves and updates the row. If you need a fresh token (e.g., after rotating registrars), POST `/challenge` with `{ "rotate_token": true }` — the existing row's token is replaced and the row reverts to `pending`.

Step 5. Once every needed domain is `verified`, flip the gate on:

```bash
curl -fsS -b cookies.txt -X PATCH -H "X-Tenant-Id: $TENANT_ID" \
  <BASE>/api/admin/tenant/oidc-config \
  -H 'Content-Type: application/json' \
  -d '{"require_verified_domain": true}'
```

After this PATCH, sign-ins from a domain that's listed but **not** verified are rejected with `OIDCRejectionReason.EMAIL_DOMAIN_NOT_ALLOWED`. The audit log records the rejection (`auth.oidc.rejected`) so you can see who was blocked.

## Safe rollback workflow

Every PUT/PATCH/DELETE on the OIDC config now appends a row to `tenant_oidc_config_revisions` capturing the **pre-mutation** snapshot. Reading the history:

```bash
curl -fsS -b cookies.txt -H "X-Tenant-Id: $TENANT_ID" \
  <BASE>/api/admin/tenant/oidc-config/history?limit=20 \
  | python3 -m json.tool
```

The response is reverse-chronological. Each row has the verb (`upsert`, `patch`, `delete`, `rollback`), the actor who made the change, and the snapshot fields. The `client_secret` ciphertext is collapsed to `has_client_secret: bool` — the plaintext never enters the history at all.

To roll back, find the revision id whose snapshot you want to restore and POST to the rollback endpoint:

```bash
curl -fsS -b cookies.txt -X POST -H "X-Tenant-Id: $TENANT_ID" \
  <BASE>/api/admin/tenant/oidc-config/rollback/<REVISION_ID>
```

Behavior:

- The current OIDC config is replaced with the snapshot's values, including the prior encrypted secret. Operators do NOT have to re-enter the secret.
- A new revision row is appended capturing the **pre-rollback** snapshot, so a rollback is itself reversible.
- If the snapshot's ciphertext can no longer be decrypted with the current connector key (because the key was rotated since), the endpoint returns **HTTP 409**. Re-enter the secret manually rather than restoring an unreadable one and bricking sign-in.
- A revision id that doesn't belong to the tenant in `X-Tenant-Id` returns **HTTP 404** — cross-tenant probes don't leak that the revision exists.
- Rolling back to the very first revision (snapshot=null, the empty pre-state) **deletes** the OIDC config. The endpoint returns `null`.

Each rollback emits a `tenant_oidc.rolled_back` event with the `to_revision_id` and the changed-fields list (no secrets). The activity feed shows it the same way as any other config event.

## Current limits

- **TTL on verification.** A verified row stays verified across config patches that don't touch `allowed_email_domains`. Lodge does not currently re-resolve the TXT record on a schedule; if the operator removes the record after verification, the row remains `verified`.
- **Custom-domain DNS verification** is a separate TXT challenge (`_lodge-verify.<hostname>`); see [`custom-domains.md`](custom-domains.md). This workflow only covers OIDC email domains.
- **Per-domain audit on sign-in rejection.** Rejections record `EMAIL_DOMAIN_NOT_ALLOWED` but don't currently distinguish "not in allowlist" from "in allowlist but not verified."
