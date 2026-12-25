# Errors

Every non-2xx response from the Lodge API carries a JSON body of shape
`{"detail": "<human-readable message>"}`. Some endpoints return richer
structured payloads; those are documented per endpoint.

## Status-code taxonomy

| Code | Meaning | Action |
|---|---|---|
| 400 | Caller-side validation: malformed JSON, bad field type | Fix the request body |
| 401 | Missing / expired / invalid credentials | Re-authenticate; for API keys, check the key isn't revoked or expired |
| 402 | The organization is read-only for billing, or a Free plan allowance is used up: `detail.code` is `billing_restricted` (unpaid after the grace period), `spend_cap_reached` (this month's usage above the plan reached the spend cap), `subscription_canceled` (the plan ended; data is deleted 30 days later) or `free_limit_reached` (`detail.resource` names the allowance) | Not retryable until an administrator resolves billing, raises the cap or upgrades in Billing & Usage (`detail.billing_url`). For `free_limit_reached` with `resource` `ai`, saving your own AI key (`detail.ai_settings_url`) also lets AI work continue. Reads and exports still work |
| 403 | Authenticated but lacks permission | Admin endpoints require `is_admin`; some endpoints require [scopes](../auth/api-scopes.md) |
| 404 | Resource missing OR caller can't see it (no oracle). Also a branch that does not belong to the addressed project: `X-Lodge-Branch-Id` sent with another project's `project_id` | Either it doesn't exist or you're outside its tenant — receiver can't tell which. For a branch mismatch, omit the header to read that project's Main |
| 409 | Conflict — duplicate slug, already-rotated key, in-flight enrollment, a branch write to a Main-only record (a Main run, resolution decision, time-series observation, or archived entity), an operation type still used by an active rule, or a stale `expected_revision` (the detail names the current revision) | Read the body to know which invariant fired |
| 410 | The entity was hard-deleted: every by-id entity read (`GET /api/ontology/entities/{id}` and its relationships, timeseries, timeline and network reads) returns its tombstone (`code` `entity_deleted`, `reason`, `successor_id`, `deleted_at`) | Follow `successor_id` when present. The deletion is final |
| 413 | Payload too large | Cut the payload size; webhook bodies, document uploads have explicit caps |
| 422 | Invalid request or an exceeded input or response bound | Check `detail`; schema validation uses Pydantic's `loc`/`msg` shape, while workbook range and byte-limit refusals use a message |
| 429 | Rate-limited | Honor `Retry-After`; SDKs surface this as `ApiError(429, ...)` |
| 500 | Server bug | Capture `X-Request-Id` (when present) and report |
| 503 | Dependency unavailable (Redis, DB connection), or the request exceeded its server-side budget | Backoff + retry; honor `Retry-After`. A budgeted read repeats unless the request is narrowed — see below |
| 504 | Timeout | The SDK timeouts also surface as 504 — same handling |

## Conditional video workspace writes

`PATCH /api/video-workspaces/{id}` accepts an optional `expected_updated_at`
from the last workspace read. Send that exact timestamp when importing or
replacing annotations so a concurrent editor's work cannot be overwritten.
The server compares versions atomically with the database update, within the
normal audited write transaction. A stale version returns `409` without changing the stored
annotations, transcript or metadata. Read the latest workspace, merge changes,
and retry with its timestamp; retrying the old snapshot is not safe.
Requests without the precondition retain the existing save behavior. Supplying
only the precondition performs no write.

## Workbook and app request bodies

`POST /api/spreadsheet-workspaces/{id}/actions` and
`POST /api/app-workspaces/capabilities` accept JSON bodies up to 2 MiB.
Larger or excessively fragmented bodies receive `413` before the action or
capability runs. Split a large workbook operation into smaller requests; use
the file upload endpoints for files. A body that does not arrive within 30
seconds receives `408`.
When the server is busy with these requests it can return `503` with
`Retry-After`; retry after that delay.

## Table profiling limits

`POST /api/tables/{id}/ontology/profile` accepts `sample_limit` from 1 to
100. Its row sample is limited to 50,000 rows and 5,000,000 cells; wider
tables use fewer sampled rows. If even one row exceeds the cell limit, the
request returns `422` without creating a partial profile.

Table preview locators with row indexes can request a span of up to 500 rows
and at most 100 individual indexes. Invalid or wider locators return `422`;
they are not silently reduced to the beginning of the table. A row-key locator
searches the whole table: when the row is past the first 500 rows, the preview
finds its position and returns that row. An empty `rows` list means the row is
not in the version you read.

## Some reads are refused rather than run past their budget

A few reads can cost more than the gateway will wait for. Rather than let one
run to completion after its answer can no longer be delivered — holding a
database connection and a concurrency permit that other callers are queued
for — the server stops it and answers `503` with `Retry-After`.

`GET` and `POST /api/ontology/entities/page` and
`POST /api/ontology/entities/timeseries-snapshot/batch` run under a 55-second
database budget. Time-series summaries can additionally impose a tighter
budget. Background refreshes of cached pages and cohorts use the same bound,
so an abandoned refresh cannot keep its database query running indefinitely.

For a budget refusal, the `detail` identifies what to narrow before retrying:
the cohort, the property list, or the time range. Ordinary snapshot reads also
retain the route's 55-second ceiling.

## Merge suggestions can still be computing

`GET /api/admin/ontology/property-values/merge-proposals` returns `503` with
`Retry-After` while a shared suggestion scan runs in the background. Retry
after that delay; concurrent polls do not start another scan. A caller whose
answer cannot be shared instead receives a terminal `504` if its private scan
exceeds its budget.

A successful response keeps its list shape and explicitly identifies the
bounded preview with `X-Lodge-Merge-Proposals-Preview: true` and
`X-Lodge-Merge-Proposals-Distinct-Value-Limit: 50000`. Its `Link` header points
to the paginated source-record API, where complete stored values remain
available. The suggestion limit describes the scan's scope; it does not assert
that the returned list exhausts every possible merge.

Concurrent identical entity-page reads share an in-progress computation when
their results can be shared safely. If the wait is saturated or expires,
`GET` and `POST /api/ontology/entities/page` return `503` with `Retry-After`;
retry the unchanged request after that delay.

## A summary projection that is still building is retryable

The same route answers `503` with a different meaning when a cohort summary
projection is read for the very first time and its build has not finished within
the request's wait budget. The body is
`{"detail": {"code": "summary_projection_warming", "message": "...",
"retry_after_seconds": 5}}` with a `Retry-After` header, and it is documented in
the endpoint's OpenAPI responses. Unlike a budget refusal this one resolves by
itself: retry unchanged after the header's delay. Only a shape's first read can
return it; once built, the projection is served durably (labelled `stale` while a
newer revision rebuilds). The hand-written SDKs retry it automatically; generated
clients and raw HTTP callers should honor `Retry-After`. Branch on
`detail.code`: `summary_projection_unavailable` (no `Retry-After`) means the
project cannot be cached and retrying will not help.

## Cross-tenant probes return 404, not 403

Throughout the Lodge API, asking for a resource that lives in a different tenant returns **404 Not Found**, not 403 Forbidden. This is intentional — a 403 vs 404 distinction would let an attacker enumerate which IDs exist across tenant boundaries. The downside is the receiver can't tell "doesn't exist" from "not yours"; the upside is no information leak.

This applies to:

- `GET /api/projects/{id}` — 404 for cross-tenant
- `PATCH /api/admin/scim/group-role-mappings/{id}` — 404 for foreign mapping
- `POST /api/admin/tenant/oidc-config/rollback/{revision_id}` — 404 for foreign revision
- `DELETE /api/auth/me/sessions/{id}` — 404 for foreign session
- GraphQL `project(id: ...)` — returns `null`, GraphQL convention for "missing or not yours"

## Retry guidance

| Status | Retryable? | Notes |
|---|---|---|
| 401 | No | Re-auth first |
| 402 | No | Billing must be resolved, the spend cap raised, or the plan started first |
| 403 | No | Permission missing — raising the question with operator is the path |
| 408 / 504 | Reads only | Transient timeouts; exponential backoff. On a write the server may have committed before the timeout: retry it only when it is idempotent by construction, otherwise read the current state first |
| 429 | Yes | Sent before any work runs. Honor `Retry-After`; never retry faster than the header says |
| 5xx (except 503) | Maybe | Bug-class errors; retry a read once after a delay, then escalate |
| 503 | Reads, and idempotent writes | Dependency outage or a budget refusal; longer backoff window. A budget refusal will repeat identically until the request is narrowed, and on a write it can follow committed work |

A write is idempotent by construction when it carries its own identity: an
entity create with `identifiers`, time-series observations with
`idempotency_key`, a pipeline trigger with `event_id`, or an operation run
created with an `Idempotency-Key` header. See
[coding-agents.md](coding-agents.md#time-limits-and-safe-retries) for the
request time limits.

The hand-written SDKs retry a `429` or `503` that names `Retry-After`, a
bounded number of times, but repeat a `503` only for reads (GET, HEAD, PUT,
and POSTs that only read) and for writes that carry an `Idempotency-Key`. They
never repeat a timeout. Anything else is the caller's decision. A simple loop
for reads:

```python
from lodge_sdk import ApiError
import time

for attempt in range(3):
    try:
        result = client.get(...)
        break
    except ApiError as exc:
        if exc.status not in (429, 503, 504):
            raise
        retry_after = (exc.body or {}).get("retry_after_seconds") or (2 ** attempt)
        time.sleep(retry_after)
```

## Structured errors

Some endpoints return structured payloads on 422 / 409 so the caller can branch programmatically:

### Read-only organization (402)

```json
{
  "detail": {
    "code": "spend_cap_reached",
    "message": "This organization reached its monthly spend cap and is read-only. An administrator can raise the cap in Billing & Usage.",
    "billing_url": "/admin/billing-usage"
  }
}
```

A read-only organization still answers `GET`, `HEAD`, sign-in, billing, AI and
tenant settings, and export requests. Queued jobs wait instead of failing and
resume once the organization can write again.

### Free plan limit reached (402)

```json
{
  "detail": {
    "code": "free_limit_reached",
    "resource": "ai",
    "message": "Your free workspace used this month's AI. Connect your own AI key or upgrade to keep going.",
    "billing_url": "/admin/billing-usage",
    "ai_settings_url": "/admin/ai"
  }
}
```

An organization on the Free plan that uses up one of its allowances is refused
only that kind of work. `resource` is `ai`, `compute`, `storage`, `egress`,
`projects` or `users`. `ai_settings_url` is present only for `ai`: saving your
own AI key there lets AI work continue at once. For every resource, upgrading
to Starter or Growth from `billing_url` lifts the limit. Free usage is never
billed, and monthly allowances refill on the first of the month (UTC).

### Onboarding step failure

```json
{
  "detail": [
    {"name": "tenant", "status": "ok", "detail": "Created tenant ..."},
    {"name": "admin_user", "status": "failed", "detail": "DuplicateAdminEmailError"}
  ]
}
```

### SCIM mapping validation

```json
{"detail": "Lodge group ... not found in tenant ..."}
```

### MFA mismatch

```json
{"detail": "Invalid code. Make sure your authenticator clock is in sync, then try again."}
```

### Open ontology operation run

Creating a second non-terminal run for the same operation and target returns
`409 Conflict` and identifies the governed run the caller should update or
display:

```json
{
  "detail": {
    "code": "operation_run_already_open",
    "message": "An open run of this operation already exists for the target.",
    "existing_run": {
      "id": "00000000-0000-4000-8000-000000000030",
      "status": "pending_approval"
    }
  }
}
```

Callers must branch on `detail.code`, not parse the human-readable message.

### Model lifecycle routes

Every model route (`/api/models/...`, `/api/model-runs/...`,
`/api/model-deployments/...`, and `/api/admin/model-*`) uses the same
`{code, message}` detail for its expected refusals. A failure no route
anticipated returns `500` with `detail.code` `model_request_failed`; the
server logs the traceback. When stored model evidence cannot be read or
written, the route returns `503` with `run_manifest_unavailable`,
`evaluation_evidence_unavailable`, or `serving_manifest_unavailable`, and no
run, approval, or deployment is recorded.

### AI the organization has not connected

An organization that brings its own AI (`ai_funding.mode` `customer_only`) never
runs on Lodge credentials. Any request that needs a chat or embedding model it
has not connected returns `409 Conflict`:

```json
{
  "detail": {
    "code": "ai_not_configured",
    "message": "Connect your own embedding provider in AI settings to use this feature.",
    "capability": "embedding",
    "settings_path": "/admin/ai"
  }
}
```

Retrying does not help. An administrator connects the model at
`settings_path`. A streamed agent run that reaches the refusal mid-run ends
with an `error` event carrying the same `code` and `settings_path`.

These shapes are stable per the endpoint's docstring; consumers can branch on `detail[0].name == "admin_user"` etc.

## Interrupted chat runs

Retry on a chat error card resumes the latest saved model history, including
completed tool calls, tool results, and provider session state. Both manual
Retry and the rate-limit countdown preserve the transcript and omit a duplicate
user prompt. A failed resume leaves the saved progress available for another
attempt. Edit and Retry on a user message still explicitly rewind that message.

The internal `POST /api/research/stream` request accepts `resume_checkpoint: true`
with an existing `conversation_id`. Normal ownership, project access, model
availability, spend limits, and active-run checks still apply. Resume rejects
new attachments or a replacement goal (`422`), and a conversation with no saved
history (`409`). Explicit retry also resumes an interrupted durable goal.

## Audit trail

Every 4xx auth-related rejection emits a structured `auth.failure` row in the audit log with:

- `actor_email` (when known)
- `reason` (`invalid_credentials`, `invalid_code`, `email_domain_not_allowed`, ...)
- `ip_address` (when the request had a client)
- `user_agent`

Operators can filter the audit dashboard by `event_type=auth.failure` to spot brute-force attempts.

## Where to read more

- [Rate limits](rate-limits.md)
- [Authentication](authentication.md)
- [SDKs](sdks.md) — the SDK error type that wraps all of these
## Live inference request control

`POST /api/model-deployments/{deployment_id}/infer` retains its completed-result
contract and required `Idempotency-Key`. Choose a unique key before submission.
While the call runs, its initiating person can read progress through
`GET /api/model-deployments/{deployment_id}/inference-requests/by-key/{idempotency_key}`.
A 404 means that no admission with that key is visible to the caller; it can also
occur before admission commits. This lookup never guesses the latest request.

The status includes the stable request ID, phase, selected route, fallback reason,
runner name, row count, timestamps and terminal error. Cancel that exact request
with `POST /api/model-inference-requests/{request_id}/cancel`. Cancellation is
idempotent and preserves an already completed result. A completed result can be
recovered with `GET /api/model-inference-requests/{request_id}/result`; a request
that has not succeeded returns 409 `inference_not_complete`.

Model, project policy, branch, original input access and current reader checks
apply to these endpoints. A local transport failure may invoke Azure once after
the local attempt is fenced and policy/budget are rechecked. An invalid claimed
identity or model response fails the request instead. Reusing an idempotency key
with different rows remains 409 `idempotency_conflict`; retrying the same key
never submits the inference twice.
