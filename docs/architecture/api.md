---
slug: /api/http-api
---

# HTTP API

Lodge exposes one HTTP API surface for the web UI and approved integrations.
Every endpoint is versioned together under the deployment's configured API
version.

Customer integrations use the deny-by-default spec at
[`docs/public-openapi.json`](../public-openapi.json). Live servers expose it at
`/api/public-openapi.json` with Swagger UI at `/api/public-docs`. It contains
only reviewed API-key operations and their required scopes. The complete
application schema remains at `/api/openapi.json` for Lodge development and
includes browser and operator routes that customer clients must not assume are
available.

## Authentication

Two schemes, documented in the spec as `ApiKeyBearer` and `SessionCookie`. An endpoint accepts either — the spec represents this as an OR requirement on every authenticated route.

### API keys (preferred for external integrations)

Issue via the admin UI:
- **Admin → API Keys** — personal keys owned by a specific user
- **Admin → Service Accounts** — machine-identity keys (no admin rights, no project access in the current release)

The plaintext key is shown **exactly once** at issuance; the server stores only a SHA-256 hash. Present it as:

```
Authorization: Bearer exk_<48-hex>
```

Admin-issued keys can be revoked at any time via the same admin UI. Service-account keys are invalidated atomically when the owning service account is deactivated.

### Session cookies (browser flow)

`POST /api/auth/login` with `{"email": "...", "password": "..."}` sets an `access_token` HttpOnly cookie that subsequent requests use automatically. This is what the web UI does and what external callers should **avoid** — use API keys instead.

## Rate limiting

Per-API-key rate limit is optional at issuance (`rate_limit_per_minute`, 0–10 000). When a key exceeds its cap, the response is `429 Too Many Requests` with:

- `Retry-After: <seconds>` (>= 1)
- `X-RateLimit-Limit: <cap>`
- `X-RateLimit-Remaining: 0`

Keys without an explicit cap are unlimited at the identity layer (gateway-level caps apply separately).

## Versioning

Breaking changes to request/response shapes bump the API major version.
Additive changes such as new fields or endpoints bump the minor version.

## Generating a client

The customer spec is OpenAPI 3.1. Any compatible generator works. Point it at
`docs/public-openapi.json` or a running server's `/api/public-openapi.json`.

The generated SDKs are the preferred path for external callers.

## Error shape

All errors follow FastAPI's default:

```json
{"detail": "human-readable message"}
```

HTTP status codes used:
- `400` — request body rejected (usually principal ambiguity or policy)
- `401` — missing/invalid credentials
- `403` — authenticated but forbidden (scope, role, policy)
- `404` — not found **OR** not accessible (anti-enumeration)
- `409` — idempotency violation / resource state conflict
- `422` — Pydantic validation failure (invalid field shape)
- `429` — rate limit exceeded (see above)
- `5xx` — server-side failure

Clients should treat `404` as an opaque "you can't reach this" — the server intentionally conflates "missing" with "no access" so endpoints aren't probe-friendly.
