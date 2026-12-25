# Public embeds

Administrators can issue revocable capability URLs for published datasets from
**Admin → Embeds**. Lodge stores only a hash of the token; the plaintext URL is
shown once.

## Modes

- `snapshot` renders the frozen publication payload.
- `interactive_network` renders the released ontology graph. It is
  available only for a published entity-network workspace.

Interactive graph tokens may have an expiry and can be revoked at any time.
They do not support a maximum view count because the viewer makes multiple
bounded graph and search requests during one visit.

The public viewer supports entity and relationship filters, one-to-three-step
neighborhood expansion, search, fit, and reset. Selecting a node opens a
bounded connection rail whose rows select the connected object without locking
the graph camera. Its default view uses the same packed WebGL projection as the
authenticated network workspace: an overview artifact paints every node
immediately, followed by the complete node-and-relationship artifact for
interaction. Explicit filtered and neighborhood views remain bounded server
queries.

An administrator may attach one optional HTTPS promotion link when issuing a
token. Lodge renders that link in the embed header, requires its label and URL
as a pair, rejects embedded URL credentials, and records clicks separately from
the standard Lodge and community CTAs.

## Security boundary

Every graph or search request revalidates the token, publication release
policy, tenant and workspace binding, and current projection freshness. Public
responses omit project, tenant, workspace, projection, source, entity,
relationship, and publication identifiers. Packed and JSON node handles use
token-bound authenticated encryption and cannot be reused across embeds.

The `/embed/` page can be framed only by Lodge-owned `joinlodge.com` origins.
It is marked `noindex`, sends no referrer, and uses a route-specific content
security policy. Public graph reads are rate-limited per token in Redis and by
the deployment-wide nginx request limit. Capability paths use a redacted nginx
access-log format, and production uvicorn access logging is disabled so
redeemable tokens are not persisted in request logs.

## Engagement telemetry

Interactive embeds record privacy-bounded engagement events:

- viewer and graph loads, latency, and returned/total graph sizes;
- searches as query length and result count only;
- selected entity type and degree;
- neighborhood depth and returned graph size;
- filter and view-control usage;
- Lodge, community, and configured promotion CTA clicks, session duration, and
  errors.

Telemetry never stores raw search text, node identifiers, URLs, IP addresses,
user identifiers, or exact viewport dimensions. Referrers are reduced to
`direct`, `joinlodge`, `reddit`, `github`, or `other`. Event names and
properties are allowlisted and size-bounded server-side. Ingestion drops events
if its Redis abuse limiter is unavailable; graph availability is unaffected.
Graph search uses a JSON request body so search text is not placed in browser
history or proxy request URLs.

Administrators can expand an interactive token row to inspect its rolling
30-day engagement summary. Revoking the token also stops graph, search, and
telemetry access. Stored events follow the deployment-wide
`LODGE_RETENTION_DAYS` purge window.
