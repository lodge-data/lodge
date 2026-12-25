# Incident response bundles

The Incident response bundle endpoint builds an admin-only forensic packet for
a declared incident window. It is meant for internal responders and auditors,
not for end-user data export.

## API

`POST /api/admin/incident-bundles`

The request includes the incident time window and optional scope filters. The
response includes matching audit events, audit-chain state, system settings,
and affected asset-lineage context. The export itself emits
`admin.incident.bundle_exported` so evidence access is recorded in the
tamper-evident audit chain.

## Operator flow

1. Declare the incident start and end time in UTC.
2. Add project, tenant, user, or asset scope when the incident is known to be
   bounded.
3. Export the bundle before making destructive remediation changes.
4. Save the bundle with the incident record.
5. After remediation, export a second bundle for the fixed state and keep both
   packets with the postmortem.

The bundle is scoped to the incident, not to a single data subject. Use the
GDPR export and erasure endpoints for user data-rights workflows.

## Project artifact recovery

When project rows are lost but immutable file, native Parquet, or Iceberg
artifacts remain intact, a system administrator can rebuild the catalog through
`POST /api/admin/dr/project-artifact-recoveries`. The manifest preserves the
project ID, tenant, owner, source files, connectors, tables, original timestamps,
and artifact integrity metadata. Tenant-scoped projects must name an active owner
from that tenant.

The request returns `202` with a durable recovery ID. Poll
`GET /api/admin/dr/project-artifact-recoveries/{recovery_id}` for the current
phase, completed artifact count, result totals, or failure text. Use
`POST /api/admin/dr/project-artifact-recoveries/{recovery_id}/cancel` to stop a
queued or running recovery. The worker checks cancellation between artifacts
and recovery phases.

Recovery verifies source-file size and SHA-256, native Parquet object location
and size, and Iceberg metadata location before attaching catalog rows. A retry
after failure is idempotent when the surviving artifact identities and metadata
are unchanged; conflicting existing catalog rows fail instead of being silently
overwritten. Only one queued, running, or cancelling recovery may exist for a
project at a time.
