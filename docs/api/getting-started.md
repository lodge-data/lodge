# Getting Started

This page walks you from "I have nothing" to "I'm calling the Lodge API in 5 minutes."

## 1. Get the base URL

For self-hosted deployments: whatever your operator told you (e.g., `https://lodge.acme.example`). For SaaS: your tenant's subdomain.

The API root is `<BASE>/api/`. Customer integrations use the reviewed spec at
`<BASE>/api/public-openapi.json` and its interactive reference at
`<BASE>/api/public-docs`.

## 2. Issue an API key

Sign in to the admin panel, go to **Admin → API Keys**, and click **New key**.
Choose exactly one project, an expiration, a rate limit, and the
[scopes](../auth/api-scopes.md) the integration needs. The **Agent operator**
preset covers governed data setup, connector configuration and sync,
pipelines, App Workspace edits, and resolution control.
The plaintext is shown **once** — save it before you click away.

```
exk_a1b2c3d4e5f6...
```

The first 8 characters (`exk_a1b2`) are visible in admin listings; the full key is never recoverable. Lose it → reissue.

For machine-to-machine integrations, prefer issuing keys against a **service account** rather than a user. See [Service accounts](service-accounts.md).

## 3. Make your first request

```bash
curl -fsS \
  -H "Authorization: Bearer $LODGE_API_KEY" \
  <BASE>/api/auth/me
```

Response:

```json
{
  "user_id": "00000000-0000-0000-0000-000000000000",
  "email": "alice@acme.example",
  "display_name": "Alice",
  "is_admin": false,
  "tenant_id": "..."
}
```

If you got a 401, the key is missing/revoked. If 403, the key lacks the scope (see [API scopes](../auth/api-scopes.md)).

## 4. Add tenant context (multi-tenant SaaS)

Every admin endpoint requires the `X-Tenant-Id` header. For non-admin endpoints, the tenant is inferred from the calling user's home tenant.

```bash
curl -fsS \
  -H "Authorization: Bearer $LODGE_API_KEY" \
  -H "X-Tenant-Id: 00000000-0000-0000-0000-000000000000" \
  <BASE>/api/admin/users
```

## 5. Install an SDK

Install the typed TypeScript client, or generate the Python client from the
deployment's reviewed contract. Neither needs a Lodge source checkout or can
include internal routes. See [SDKs](sdks.md) for configuration.

```bash
npm install @lodge-labs/api-client
```

## 6. Handle errors uniformly

All endpoints return `{"detail": "..."}` on 4xx/5xx. With the generated Python
client, `raise_on_unexpected_status=True` raises `errors.UnexpectedStatus` for
any status the contract does not declare; `sync_detailed` returns every
response with its `status_code` and raw `content` so you can branch on it:

```python
import json

from lodge_api_client import AuthenticatedClient
from lodge_api_client.api.projects import get_project_workspace

client = AuthenticatedClient(base_url=base_url, token=api_key)
response = get_project_workspace.sync_detailed(project_id=project_id, client=client)
if response.status_code == 404:
    print("not found")
elif response.status_code == 429:
    retry_after = int(response.headers.get("Retry-After", "60"))
    # back off and retry
elif response.status_code >= 400:
    raise RuntimeError(json.loads(response.content)["detail"])
```

See [Errors](errors.md) for the full taxonomy.

## What's next

- **Programmatic flow:** [Service accounts](service-accounts.md) for unattended CI/integration work.
- **Coding agents:** [Drive Lodge from a coding agent](coding-agents.md) for data setup, App Workspace edits, and resolution control.
- **Webhooks:** [Webhooks](webhooks.md) when you want push notifications instead of polling.
- **Composed reads:** [GraphQL](graphql.md) for one-round-trip dashboard queries.
- **MFA / SSO:** [Authentication](authentication.md) for the human sign-in surfaces (TOTP, WebAuthn, OIDC, SAML, SCIM).
