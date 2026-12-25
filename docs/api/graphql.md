# GraphQL Gateway

Lodge exposes a read-only GraphQL gateway at `POST /api/graphql`. Auth + tenant gating mirror the REST surface: a token that authorizes `GET /api/projects` authorizes the equivalent GraphQL query.

## Why GraphQL alongside REST

The REST surface is the canonical write path; the SDKs and the admin panel both use it. GraphQL serves a different need:

- **Composed dashboards** that need 5 disparate resources in one round trip.
- **External integrations** that want to project a small set of fields rather than full Pydantic Read shapes.
- **Frontend metadata layers** where the cost of a separate HTTP call per panel hurts perceived latency.

GraphQL is intentionally read-only. Mutations stay on REST so writes, audit events, and invariant checks all pass through one canonical surface.

## Schema

```graphql
type Query {
  me: MeNode!
  tenants: [TenantNode!]!
  projects(limit: Int = 50): [ProjectNode!]!
  project(id: ID!): ProjectNode
  documents(projectId: ID!, limit: Int = 50): [DocumentNode!]!
}

type MeNode {
  userId: ID!
  email: String!
  displayName: String!
  isAdmin: Boolean!
  tenantId: ID
}

type TenantNode {
  id: ID!
  name: String!
  slug: String!
  status: String!
}

type ProjectNode {
  id: ID!
  name: String!
  description: String
  tenantId: ID
  ownerId: ID
}

type DocumentNode {
  id: ID!
  title: String
  projectId: ID!
  tenantId: ID
  mimeType: String
}
```

## Auth

The gateway uses FastAPI's `get_current_user` dependency. Cookie auth, bearer tokens, and API keys all work; the GraphQL layer is just another consumer of the same resolver.

```bash
curl -fsS -X POST <BASE>/api/graphql \
  -H 'Content-Type: application/json' \
  -H "Authorization: Bearer $LODGE_API_KEY" \
  -d '{"query": "{ me { email isAdmin } projects { id name } }"}'
```

## Tenant gating

| Field | Rule |
|---|---|
| `me` | Returns the calling user's identity. |
| `tenants` | Admins see every tenant; non-admins see exactly their home tenant. |
| `projects` / `project(id)` | Tenant-scoped for non-admins. Cross-tenant `project(id: ...)` returns `null`, not an error — GraphQL convention is "missing or not yours" → `null`. |
| `documents(projectId: ...)` | Tenant-scoped via the underlying project: when the project lives in a different tenant from the caller, the result is `[]`. |

Cross-tenant probes never raise 403 from the GraphQL surface; the `null`/`[]` shape avoids the error path altogether.

## GraphiQL

In any non-`production` environment, `GET /api/graphql` serves the GraphiQL playground for ad-hoc queries. Disabled in production via `settings.environment`.

## Limits

- **Read-only.** Mutations stay on the REST API.
- **No DataLoader yet.** Each resolver runs its own SELECT. Acceptable for the current schema; if profiling surfaces N+1 hot paths, add batching before widening the schema.
- **`limit` is bounded** to 1..200 server-side. A query that asks for more raises a GraphQL error rather than silently truncating.

## Complexity, rate, and audit

The gateway has runtime bounds for query complexity, request rate, and auditability:

| Bound | Default | Why |
|---|---|---|
| Max query depth | 8 | Pathological introspection-walk attacks return errors before the resolver runs. |
| Max alias count | 30 | Stops alias-fanout attacks (asking for the same field 1000x via aliases). |
| Max tokens | 2000 | Caps single-payload size before the parser allocates AST nodes. |
| Per-principal rate | 120 req / 60s | Sliding window keyed on `user_id` (or service-account id). Over-cap requests fail with a GraphQL error, not 429 — convention is `data: null` + `errors[]`. |

Every successful operation emits an `api.graphql.query` audit row carrying:

- `operation_name`
- `variable_keys` (sorted list of names — values are NEVER recorded; variables can carry sensitive ids/search strings)
- `principal_kind` (`user` / `service_account`)

Failed operations (depth/alias/token bounds, rate-limit miss) do NOT emit an audit row — they short-circuit before the resolver yields, so the audit emission's `yield` boundary never runs. The standard request-logging middleware still captures the HTTP-level event.

## Where to read more

- [Rate limits](rate-limits.md) — query complexity limits, rate limits, and retry behavior
