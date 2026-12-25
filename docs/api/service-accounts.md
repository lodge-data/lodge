# Service Accounts

Machine identities for unattended programmatic access. Use a service account when:

- A CI pipeline needs to push data into Lodge.
- An external integration needs ongoing read access.
- A scheduled script needs to run without a human re-authenticating.

Service accounts are distinct from human users — they have no password, no MFA, no admin flag. They exist solely to own [API keys](../auth/api-scopes.md) and can be deactivated as a unit when an integration is decommissioned.

## Lifecycle

```bash
# 1. Admin creates the service account
curl -fsS -b cookies.txt -X POST <BASE>/api/service-accounts \
  -H 'Content-Type: application/json' \
  -d '{
    "name": "ci-runner",
    "description": "Drone CI pushes ingestion jobs",
    "scopes": ["write:documents", "read:projects"]
  }'
```

Response carries the row's UUID. Take it to step 2.

```bash
# 2. Issue a key for the service account
curl -fsS -b cookies.txt -X POST <BASE>/api/api-keys \
  -H 'Content-Type: application/json' \
  -d '{
    "name": "ci-runner-prod-key",
    "service_account_id": "...",
    "rate_limit_per_minute": 600,
    "expires_at": "2027-05-01T00:00:00Z"
  }'
```

Response (one-time view):

```json
{
  "id": "...",
  "service_account_id": "...",
  "key_prefix": "exk_a1b2",
  "plaintext": "exk_a1b2c3d4...",
  "scopes": [],
  "expires_at": "2027-05-01T00:00:00+00:00"
}
```

Capture `plaintext` — the server can never display it again. Set the [scopes](../auth/api-scopes.md) at issuance time or via PATCH:

```bash
# 3. Set the key's scopes (intersected with the SA's defaults at runtime)
curl -fsS -b cookies.txt -X PATCH <BASE>/api/api-keys/$KEY_ID/scopes \
  -H 'Content-Type: application/json' \
  -d '{"scopes": ["write:documents"]}'
```

## At runtime

The CI pipeline uses the key like any bearer token:

```bash
curl -fsS \
  -H "Authorization: Bearer $LODGE_CI_KEY" \
  <BASE>/api/projects/$PROJECT_ID/documents
```

The runtime gate enforces the **intersection** of the key's scopes and the service account's scopes — narrowing the SA after the fact (e.g., revoking `write:documents` from the SA defaults) tightens every key in one move.

## Rotation

Suspect a leak, or hitting a periodic-rotation policy? See [Key rotation](../auth/api-key-rotation.md). The rotated key keeps working for a configurable grace window so CI can roll the new value without an outage.

```bash
curl -fsS -b cookies.txt -X POST <BASE>/api/api-keys/$KEY_ID/rotate \
  -H 'Content-Type: application/json' \
  -d '{"grace_hours": 24}'
```

## Deactivation

When an integration is decommissioned:

```bash
# Deactivate the service account (cascades to its keys via the FK)
curl -fsS -b cookies.txt -X DELETE <BASE>/api/service-accounts/$SA_ID
```

This sets `deactivated_at` on the SA row; the verify path immediately rejects keys owned by the SA. Audit trail is preserved — the rows stay for compliance, and a future re-activation is just a column update.

## Observability

Every key carries a `last_used_at` updated opportunistically by the verify path. Listings show stale keys for the [idle-revoke sweep](../auth/api-key-rotation.md) at `POST /api/api-keys/revoke-idle`.

Audit verbs emitted:

- `api_key.issued` — at issuance
- `api_key.revoked` — manual revoke + idle sweep
- `api_key.rotated` — manual rotation start
- `api_key.rotation_finalized` — auto-revoke after grace
- `service_account.created`
- `service_account.deactivated`

## TypeScript SDK

```ts
import { createClient } from "@lodge/sdk";

const client = createClient({
  baseUrl: "https://lodge.acme.example",
  apiKey: process.env.LODGE_CI_KEY,
});
const entities = await client.ontology(projectId).listEntities({ limit: 100 });
```

Use `configureAppSdk` instead when lifting App Workspace source with unchanged
named `@lodge/sdk` imports. Keep the service-account key on the server; browser
bundles should call a same-origin backend proxy.

## Python SDK

```python
from lodge_sdk import LodgeClient

with LodgeClient(
    base_url="https://lodge.acme.example",
    api_key=os.environ["LODGE_CI_KEY"],
) as client:
    docs = client.get(f"/api/projects/{project_id}/documents")
```

## Where to read more

- [API scopes](../auth/api-scopes.md) — vocabulary and runtime gate
- [Key rotation](../auth/api-key-rotation.md) — overlapping validity
- [Errors](errors.md) — how 401/403/429 surface
