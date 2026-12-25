---
hide_table_of_contents: true
title: Build with the API
description: Integrate with Lodge through scoped credentials, project-aware endpoints, webhooks, and SDK contracts.
---

import AnnotatedScreenshot from '@site/src/components/AnnotatedScreenshot';

# Build with the API

The Lodge API exposes the same tenant, project, capability, policy, provenance, and operation boundaries as the product
interface. Use it to integrate systems; do not automate a person's browser session.

<AnnotatedScreenshot
  src="/img/api/api-reference.png?v=91895454466a"
  width={1000}
  alt="The generated API reference."
  caption="The generated API reference, browsable from the top navigation, covers the endpoints Lodge supports for integration."
  callouts={[]}
/>

## Authenticate

Use a deployment-supported scoped API key, service account, or application authentication flow. Give the credential
only the project capabilities its integration needs. Store secrets outside source code and rotate them through the
supported credential lifecycle.

## Request model

The deployment base path is `/api`. JSON request and response schemas are documented in the
[generated API reference](/api-reference). Preserve returned IDs and typed error details. A `2xx` response establishes
request success; do not infer completion of queued work until the run reaches a terminal status.

## Writes

Use stable idempotency keys where an endpoint supports them. For ontology changes, create or apply an operation instead
of patching a presentation object. For table updates, preserve the intended asset and transaction semantics rather than
creating a new table on every retry.

## Asynchronous work

Poll a persisted run endpoint, subscribe to a webhook, or use the documented event mechanism. Handle failed,
cancelled, and stalled states explicitly. Exponential backoff does not replace a bounded retry policy.

## Errors and rate limits

Treat `401` as missing or invalid authentication, `403` as insufficient capability or policy, `404` as unavailable in
the caller's visible scope, `409` as a state or revision conflict, `422` as invalid input, and `429` as a bounded rate
or quota response. Use the server's retry guidance where provided.

## App SDK

Project-owned React applications use the brokered Lodge SDK rather than embedding service credentials. The host binds
calls to the authenticated project context and exposes only the app-runtime contract.

## Make a first request

Create a scoped API key or service account, then verify the caller before building a larger integration:

```bash
export LODGE_BASE_URL="https://your-lodge-host.example"
export LODGE_API_KEY="exk_..."

curl --fail-with-body \
  -H "Authorization: Bearer ${LODGE_API_KEY}" \
  "${LODGE_BASE_URL}/api/auth/me"
```

The response should identify the principal and its tenant. If it returns HTML, the URL probably omitted `/api`; if it
returns `401`, rotate or replace the credential before continuing.

## Integration checklist

1. Give the identity only the scopes and project access the integration requires.
2. Read the endpoint schema from the [OpenAPI reference](/api-reference) and generate or validate request types.
3. Keep returned project and asset IDs; do not discover resources by scraping display text.
4. For a mutation, send the endpoint's supported idempotency key and persist the returned run or resource ID.
5. Treat queued or running as incomplete. Poll the run endpoint or consume signed webhooks until terminal.
6. Record `X-Request-Id`, structured error detail, and target ID on failure without logging credentials or full
   sensitive payloads.

## Error handling

Do not retry every error. Authentication and permission errors require correction; validation errors require a new
request; conflict errors require reading current state. Retry `429`, `503`, and timeouts only with a bounded policy and
the server's `Retry-After` guidance. A cross-tenant or inaccessible object is intentionally indistinguishable from a
missing object and normally returns `404`.

## Detailed guides

- [API quick start](../api/getting-started.md)
- [Authentication](../api/authentication.md) and [service accounts](../api/service-accounts.md)
- [Errors](../api/errors.md) and [rate limits](../api/rate-limits.md)
- [SDKs](../api/sdks.md), [webhooks](../api/webhooks.md), and
  [external pipeline triggers](../api/external-automation-triggers.md)
- [Entity sources and exact citations](../api/entity-sources.md)
- [Relationship traversal](../api/relationship-traversal.md)
