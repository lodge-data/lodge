# Network analysis

Network totals and relevance scores describe the records the current reader may
read and aggregate. Public reads also apply the embed operation. Private analysis
never serves a shared graph artifact or a different reader's results. Display
windows and display filters select what to draw; they do not redefine the
analytics population. Their node scores come from the full current
caller-admitted projection, matching entity metrics and open-graph semantics.

## Preparation and controls

A restricted network with more than 256 admitted records or 2,048 connections is
prepared in the graph worker. The initiating read returns HTTP 202 with
`detail.code=network_analysis_pending`, `artifact_request` status/progress, and
`Retry-After: 1`. Signed-in responses also identify the project. Poll
`GET /api/network/graph/binary/artifact-requests/{id}` until the request succeeds,
then repeat the original read. Cancellation is
`POST /api/network/graph/binary/artifact-requests/{id}/cancel`; a cancelled or
failed poll ends preparation and presents an error. A later explicit read may
retry the job. The workbench displays progress and a cancel control while waiting.

The published-app equivalents use the publication's public network prefix and
principal. Legacy interactive embeds receive a `status_path` scoped to their
token: `GET /api/embeds/{token}/graph/analysis/{id}` and
`POST /api/embeds/{token}/graph/analysis/{id}/cancel`. These controls require the
same live reader, project, branch and projection that authorized preparation.
They cannot control another reader's job or a packed graph artifact.

The worker restores the signed reader for source queries, checks cancellation
through graph construction and algorithm phases, and publishes private metrics
in batches of at most 1,000. Every result read and publication checks current
access, membership, publication and token state. Access changes require a new
analysis; old results are not displayed during preparation. The existing bounded
request maintenance removes old terminal analyses and their private derived rows,
retaining its newest audit rows. Active jobs are retained.

## Exact counts and pagination

`GET /api/network/stats` retains exact global `node_count` and `edge_count`.
`communities`, `type_counts` and `relationship_type_counts` are bounded global
pages, accompanied by `communities_page`, `type_counts_page` and
`relationship_type_counts_page`. Each metadata object exposes `offset`, `limit`,
`total`, `has_more`, `next_offset` and `complete`. `complete` means the response
contains the whole collection from offset zero. Counts never describe only the
returned graph window.

Use `community_offset`/`community_limit` (default 0/100), `type_offset`,
`relationship_type_offset` and `type_limit` (default 0/0/100). Limits range from
1 to 1,000. Follow `next_offset` until `has_more` is false to retrieve every item.
Type pages are ordered by name; community pages by decreasing size then ID.

Interactive public graph responses carry the first exact type pages and their
metadata. Retrieve subsequent pages with
`GET /api/embeds/{token}/graph/type-counts?kind=entity&offset=100&limit=100`
(or `kind=relationship`). The public graph's type pickers provide Load more and
retry controls, with the complete global total visible in that action. Large
restricted populations use the same preparation and cancellation contract.
