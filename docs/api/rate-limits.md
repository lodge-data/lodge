# Rate Limits

Lodge applies short-window rate limits to login attempts, API keys, and GraphQL queries. Configured deployment and tenant resource allowances provide a separate admission gate.

## Deployment and tenant allowances

System administrators configure resource allowances in **System Config → Resource limits**
and tenant settings. Exhausted HTTP request or transfer allowances return HTTP 429
with a structured `detail` containing `code`, `metric`, and `message`. These are
capacity refusals and do not promise a retry time: a lifetime cap, unresolved
reservation, or administrator change may be involved. Do not repeatedly retry
them as a short-window rate limit.

Authentication and capacity configuration remain available for recovery. Paid
admin jobs and exports remain subject to admission. Accepted streams finish in
full, with their actual transfer counted afterward. See [resource accounting](../cost-controls.md)
for periods, included AI, tenant credentials, and settlement.

## Login (per-IP)

`POST /api/auth/login`, `POST /api/auth/mfa/verify`, `POST /api/auth/mfa/confirm`, `POST /api/auth/webauthn/register/verify`, `POST /api/auth/webauthn/login/verify`, `DELETE /api/auth/mfa`:

| | Default |
|---|---|
| Window | 60 seconds (sliding) |
| Cap | 10 attempts |
| Key | client IP |

Brute-force attempts past the cap return 429. The MFA endpoints share the bucket, so a single IP can't separately burn through password attempts, TOTP codes, and WebAuthn challenges.

## Per-key (programmatic)

Each `api_keys` row has an optional `rate_limit_per_minute`:

```json
{"rate_limit_per_minute": 600}
```

NULL = no per-key cap. Set on issuance or via PATCH:

```bash
curl -fsS -b cookies.txt -X PATCH <BASE>/api/api-keys/$KEY_ID \
  -H 'Content-Type: application/json' \
  -d '{"rate_limit_per_minute": 600}'
```

Over-cap requests return 429 with:

```json
{
  "detail": "API key rate limit exceeded (600 req/min). Retry in 12s.",
  "retry_after_seconds": 12
}
```

Plus the standard `Retry-After`, `X-RateLimit-Limit`, `X-RateLimit-Remaining` headers.

The bucket lives in Redis and fails OPEN on Redis outage — a Redis hiccup admits requests rather than 429ing legitimate traffic. (Compare: the auth-token revocation gate fails CLOSED, because admitting a revoked token is worse than rejecting a valid one.)

## GraphQL (per-principal)

`POST /api/graphql`:

| | Default |
|---|---|
| Window | 60 seconds (sliding) |
| Cap | 120 queries |
| Key | `user_id` (or service-account id) |

Per-principal isolation means a noisy client can't deny service to siblings on the same IP. Over-cap returns the GraphQL convention: `data: null` + `errors: [{"message": "GraphQL request rate limit exceeded ..."}]`, NOT HTTP 429 — GraphQL clients expect HTTP 200 with structured errors regardless.

The complementary [complexity bounds](graphql.md#complexity-rate-and-audit) (max depth 8, max alias count 30, max tokens 2000) reject pathological queries before they hit the rate bucket.

## Webhook delivery (per-subscription)

Outbound webhook delivery has its own retry policy — see [Webhooks](webhooks.md#retries--dead-letter). Failed deliveries don't count against any of the inbound rate limits; they're a Lodge-driven retry loop.

## What you can do

| Layer | Operator knob |
|---|---|
| Login | `LODGE_LOGIN_RATE_MAX` / `LODGE_LOGIN_RATE_WINDOW` env vars (defaults sane for most installs) |
| Per-key | PATCH the key's `rate_limit_per_minute` field |
| Per-key in flight | The key's `max_concurrent_requests` at issue, else the tenant plan's **Concurrent requests per API key**, else its **Concurrent requests**. A key's requests take slots from their own lane, never from the workspace's people. |
| GraphQL | Fixed query-complexity and rate constants (not operator-tunable) |
| Webhook | Per-subscription `max_attempts`, `backoff_seconds` fields |

## Honor `Retry-After`

Short-window HTTP rate-limit responses include a `Retry-After` header (in seconds).
The TypeScript and Python SDKs wait out a `429` or `503` that names `Retry-After`
on their own (three retries, at most ten seconds each, with jitter; tune with
`retry` / `RetryPolicy`) and revalidate repeated reads with `If-None-Match`.
The SDKs surface the response body's `retry_after_seconds` on `ApiError.body`.
Capacity refusals described above require handling their structured detail separately.
A client retrying short-window limits respects the delay:

```python
import time
from lodge_sdk import ApiError

for attempt in range(5):
    try:
        return client.get(path)
    except ApiError as exc:
        if exc.status != 429:
            raise
        retry_after = (exc.body or {}).get("retry_after_seconds", 2 ** attempt)
        time.sleep(retry_after)
```

## Where to read more

- [Errors](errors.md) — the 429 response shape
- [GraphQL](graphql.md) — complexity and rate guards
- [Service accounts](service-accounts.md) — rate-limit setting at issuance time
