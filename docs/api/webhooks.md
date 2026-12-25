# Webhooks

Push-notification surface for async integrations. Subscribe to a verb pattern, get HTTP POSTs to your URL when matching events fire.

## Receive manufacturing connector events

`POST /api/connectors/{connector_id}/webhook` accepts signed inbound events from
Paperless Parts or an Epicor event bridge. It authenticates the connector's
webhook signature, not a Lodge session. A 202 response confirms durable receipt;
processing continues in cancellable connector ingestion jobs. See
[manufacturing connector setup](connector-events.md)
for signing, limits, deduplication, recovery, and event-table semantics.

## Stripe billing events

`POST /api/billing/stripe/webhook` receives Stripe's events for self-serve
billing. Each delivery is verified against `LODGE_STRIPE_WEBHOOK_SECRET` using
the `Stripe-Signature` header over the exact body (400 when it does not match,
503 when the secret is unset). Each event id is applied once, so Stripe's
redeliveries are harmless. Point the Stripe dashboard endpoint at this path and
subscribe to `checkout.session.completed`, `customer.subscription.updated`,
`customer.subscription.deleted`, `customer.subscription.trial_will_end`,
`invoice.paid`, `invoice.payment_failed`, `invoice.marked_uncollectible`,
`invoice.voided` and `payment_method.attached`.

The subscription events carry the plan's platform fee. Lodge re-reads the
subscription from Stripe on each one, so deliveries that arrive out of order
still leave the organization on Stripe's current plan, interval and state. An
event Lodge must never apply (another customer's subscription, a price that
is not a Lodge plan) is stored with the outcome `rejected` and logged instead
of being retried.

The subscription endpoints below are Lodge's **outbound** webhook interface and
use a different signature format.

## Subscribe

```bash
curl -fsS -b cookies.txt -X POST <BASE>/api/webhook-subscriptions \
  -H 'Content-Type: application/json' \
  -d '{
    "name": "audit-mirror",
    "url": "https://audit.acme.example/lodge-webhook",
    "verb_pattern": "document.*",
    "secret": "shhh-this-signs-the-hmac",
    "active": true
  }'
```

`verb_pattern` is a glob against the [DomainEvent verb vocabulary](../admin-panel/audit-and-logs.md):

| Pattern | Matches |
|---|---|
| `document.*` | every document.create, document.update, document.archive, ... |
| `entity.merged` | one specific verb |
| `tenant_oidc.*` | every tenant OIDC config event |
| `*` | EVERY event (use with care; high volume) |

The `secret` is HMAC-SHA256 keyed and used to sign every delivery — stored encrypted at rest, never returned in subsequent reads.

## Delivery shape

Lodge POSTs the event body as-is plus three signature headers:

```
POST /lodge-webhook HTTP/1.1
Content-Type: application/json
X-Lodge-Event-Id: <uuid of the source DomainEvent>
X-Lodge-Timestamp: 2026-05-02T01:23:45.678Z
X-Lodge-Signature: <base64(HMAC-SHA256(secret, raw_body))>

{"verb": "document.create", "actor_id": "...", "tenant_id": "...", "payload": {...}}
```

## Verify the signature

Receivers MUST compute the HMAC over the **raw request body** (not a re-serialized JSON dict) and compare to `X-Lodge-Signature` using a constant-time check.

### Python

```python
import base64
import hashlib
import hmac
from fastapi import Request, HTTPException

WEBHOOK_SECRET = b"shhh-this-signs-the-hmac"

async def verify(request: Request) -> bytes:
    raw = await request.body()
    presented = request.headers.get("X-Lodge-Signature", "")
    expected = base64.b64encode(
        hmac.new(WEBHOOK_SECRET, raw, hashlib.sha256).digest()
    ).decode()
    if not hmac.compare_digest(presented, expected):
        raise HTTPException(status_code=401, detail="invalid signature")
    return raw
```

### Node

```js
import crypto from "node:crypto";

function verifyLodgeWebhook(rawBody, signature, secret) {
  const expected = crypto
    .createHmac("sha256", secret)
    .update(rawBody)
    .digest("base64");
  return crypto.timingSafeEqual(
    Buffer.from(expected),
    Buffer.from(signature),
  );
}
```

## Replay protection

Each delivery includes `X-Lodge-Event-Id` (the source `DomainEvent.id`). Receivers SHOULD dedupe on this id with a short-lived cache (Redis SET with TTL) — Lodge retries on 5xx responses with exponential backoff, and a duplicate delivery from a retry would otherwise re-trigger the receiver's side effect.

`X-Lodge-Timestamp` is the dispatch wall-clock. Receivers MAY reject deliveries whose timestamp is more than ~5 minutes off the local clock as a liveness check; deliveries past that window are extremely likely to be replayed by an attacker rather than a Lodge retry.

## Retries + dead-letter

| Receiver responds | Lodge does |
|---|---|
| 2xx | Marks delivery success |
| 4xx (except 408 / 429) | Marks delivery failed; no retry — the receiver's contract is broken |
| 408 / 429 / 5xx / network error | Exponential backoff up to 5 attempts; final state captured in `webhook_deliveries` |

Operators inspect deliveries via:

```bash
curl -fsS -b cookies.txt \
  '<BASE>/api/webhook-subscriptions/$SUB_ID/deliveries?status=failed&limit=50'
```

Each row carries the request body, response status, and error message (when applicable).

## Test delivery

Use the test endpoint to validate URL + signature wiring before going live:

```bash
curl -fsS -b cookies.txt -X POST \
  <BASE>/api/webhook-subscriptions/$SUB_ID/test
```

Lodge sends a synthetic `webhook.test` event to your URL. The response body shows what the receiver returned — useful when the URL is behind a misconfigured proxy.

## Rotate the secret

```bash
curl -fsS -b cookies.txt -X POST \
  <BASE>/api/webhook-subscriptions/$SUB_ID/rotate-secret \
  -H 'Content-Type: application/json' \
  -d '{"new_secret": "shhh-the-new-one"}'
```

After rotation, every subsequent delivery uses the new secret. Lodge does NOT support overlapping-validity for webhook secrets today, unlike API-key rotation. The receiver must update its stored secret atomically with the rotation call.

## Observability

Audit verbs:

- `webhook.subscription.created` / `.updated` / `.deleted`
- `webhook.delivery.success` / `.failure`
- `webhook.secret.rotated`

The `webhook_deliveries` table holds every attempt — the [Audit + logs](../admin-panel/audit-and-logs.md) page covers the retention model.

## Where to read more

- [Authentication](authentication.md) — admin endpoints require a logged-in admin
- [Errors](errors.md) — what receivers should return for retryable vs fatal failures
