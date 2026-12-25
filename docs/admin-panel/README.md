# Admin panel

The admin panel is the operator's control surface for everything
in Lodge: user management, LLM configuration, auditing, backups,
and system settings. Every page documented here maps to a sidebar
link in the admin panel.

To access the admin panel: open the account menu in the workspace
header, then choose **Admin panel**. Only users with the admin flag
can see this option.

## Pages

| Group | Page | Route | What it does | Guide |
| --- | --- | --- | --- | --- |
| Dashboard | Dashboard | `/admin` | Admin overview and quick access cards | this page |
| System | Integrations | `/admin/integrations` | Tenant-scoped credentials for third-party services, including connector sign-in apps | [Email delivery](../email-delivery.md), [Connector OAuth apps](../connectors/oauth-apps.md), [system-config.md](system-config.md) |
| System | System Health | `/admin/system` | Live dependency checks, uptime, and runtime counters | [System Health](#system-health) |
| System | Realtime | `/admin/realtime` | Realtime collaboration health and active connections by project | - |
| System | Backups | `/admin/backups` | Database snapshots and restore guidance | [backups.md](backups.md) |
| System | Disaster recovery | `/admin/dr` | Configured Lodge WAL-G and restore-drill checks; provider backups require separate verification | [backups.md](backups.md) |
| System | Asset restore | `/admin/asset-restore` | Browse archived assets across kinds and restore them | [backups.md](backups.md) |
| System | Config | `/admin/config` | Runtime configuration and feature flags | [system-config.md](system-config.md) |
| Data | Projects | `/admin/projects` | Create, edit, and manage projects across the team | [users-and-projects.md](users-and-projects.md) |
| Data | Asset Health | `/admin/asset-health` | Cross-project lineage exceptions and health task actions | [scheduled-tasks.md](scheduled-tasks.md) |
| Data | Storage | `/admin/storage` | Per-project storage footprint | [system-config.md](system-config.md) |
| Data | Quality Rules | `/admin/quality-rules` | Define and run data quality rules | [scheduled-tasks.md](scheduled-tasks.md) |
| Data | Glossary | `/admin/glossary` | Shared terminology across the catalog | [users-and-projects.md](users-and-projects.md) |
| Data | Custom Fields | `/admin/asset-custom-fields` | Define schema extensions on assets | [users-and-projects.md](users-and-projects.md) |
| Operations | Asset Graph Runtime | `/admin/assets` | Compute-asset registry, backfills, stale nodes, and retry queue | [scheduled-tasks.md](scheduled-tasks.md) |
| Operations | Scheduled Tasks | `/admin/scheduled-tasks` | Worker-backed recurring jobs, cadence overrides, progress, and cancellation | [scheduled-tasks.md](scheduled-tasks.md) |
| Operations | SLO Overview | `/admin/slo` | Service-level objective tracking and burn rates | - |
| Operations | Observability | `/admin/observability` | Traces, metrics, and external observability links | - |
| Operations | Search | `/admin/search` | Search index and reindex controls | - |
| Operations | Alert Channels | `/admin/alert-channels` | Outbound webhook destinations for operational alerts | [audit-and-logs.md](audit-and-logs.md) |
| Access | Users | `/admin/users` | Manage accounts, admin privileges, and access | [users-and-projects.md](users-and-projects.md) |
| Access | Invitations | `/admin/invitations` | Pre-approve people to sign in to this organization. A tenant user manager invites into their own tenant; granting admin on first login needs the administrator capability. An invitation applies only to a sign-in through its own tenant. | [../auth/authorization.md](../auth/authorization.md) |
| Access | Groups | `/admin/groups` | Organization-wide groups that project admins can grant roles to | [users-and-projects.md](users-and-projects.md) |
| Access | Access Control | `/admin/access-control` | Define roles and agent authority, verified row scopes, tenant grants, data markings, clearance, and classification | [../auth/authorization.md](../auth/authorization.md) |
| Access | API Keys | `/admin/api-keys` | Programmatic access tokens for integrations | [../auth/api-key-rotation.md](../auth/api-key-rotation.md) |
| Access | Embeds | `/admin/embeds` | Revocable snapshot and interactive graph embeds with engagement summaries | [../api/public-embeds.md](../api/public-embeds.md) |
| Access | Webhooks | `/admin/webhooks` | Outbound event subscriptions | [../api/webhooks.md](../api/webhooks.md) |
| Access | AI | `/admin/ai` | An organization that brings its own AI connects its chat and search models here; each key is tested before it is saved | [../llm-providers/README.md](../llm-providers/README.md#organizations-that-bring-their-own-ai) |
| Access | Providers | `/admin/providers` | Configured LLM and embedding providers | [llm-models.md](llm-models.md) |
| Access | Models | `/admin/models` | Per-task model selection and overrides | [llm-models.md](llm-models.md) |
| Compliance | Audit Log | `/admin/audit` | Hash-chained record of admin actions | [audit-and-logs.md](audit-and-logs.md) |
| Compliance | Audit Destinations | `/admin/audit-destinations` | Forward audit events to external SIEMs | [audit-and-logs.md](audit-and-logs.md) |
| Compliance | Evidence | `/admin/evidence` | SOC 2 / HIPAA aggregated controls snapshot | [audit-and-logs.md](audit-and-logs.md) |
| Compliance | SOC 2 Controls | `/admin/compliance-controls` | Per-control implementation status with evidence pointers | [audit-and-logs.md](audit-and-logs.md) |
| Compliance | Security Review | `/admin/security-review` | Active service accounts, API keys, webhooks, share links, embed tokens, and audit destinations | [audit-and-logs.md](audit-and-logs.md) |
| Compliance | Compliance Flags | `/admin/compliance-flags` | FERPA and ITAR/EAR per-project classification | [users-and-projects.md](users-and-projects.md) |
| Compliance | Retention Policies | `/admin/retention-policies` | Per-asset-kind archive-after schedules | [scheduled-tasks.md](scheduled-tasks.md) |
| Compliance | Broadcast | `/admin/broadcast` | System-wide notice for signed-in users | [broadcast.md](broadcast.md) |
| Ontology | Data Map | `/admin/ontology-studio` | Launches the project's Data Map workspace: schema definition, structural validation, extraction/projection/resolution runs, curation queues, contracts, snapshots, OWL import/export, and rename migration | this page |
| Ontology | Edge Types | `/admin/edge-types` | Govern the typed vocabulary used by asset lineage edges | - |
| Enterprise | Tenants | `/admin/tenants` | Provision tenants and manage branding, domains, settings, and lifecycle | - |
| Enterprise | Authentication | `/admin/authentication` | SSO, invitations, SCIM provisioning, and sign-in policy | [oidc-domain-verification.md](oidc-domain-verification.md), [../auth/saml.md](../auth/saml.md), [scim-group-mapping.md](scim-group-mapping.md) |
| Enterprise | Billing & Usage | `/admin/billing-usage` | Tenant usage, limits, billing export, and project attribution | [tenant-summary.md](tenant-summary.md) |
| Cost | Model Usage | `/admin/usage` | LLM, embedding, token, and per-user spend | [llm-models.md](llm-models.md) |
| Cost | Model Compute | `/admin/model-compute` | Connect customer GPU machines through a guided walkthrough and one install command, group them, disable and re-key them, and set the model compute budget | [models](../capabilities/models.md) |

## Dashboard

Dashboard metrics appear as each request completes. The latest audit check shows the most recent saved verification and its completion time; loading or refreshing the dashboard does not run a new audit-chain scan. Run verification from Audit when a fresh compliance check is required.

## System Health

The System Health page shows the status of each infrastructure
component (database, cache, worker, scheduler). If a component
shows as unhealthy, background work such as ingestion, extraction,
and scheduled tasks may be delayed until it recovers. On a managed
deployment, contact your Lodge support channel if a component
stays unhealthy.

The audit-chain fraction is the number of rows verified before the first
failure over the total number of rows; it is not a count of altered rows.

## Ontology Operations

Entity types can be marked as operational from the Data Map schema
pages. Operators define the allowed states directly on the entity type, then
add operation actions for that same type. An operation action is part of the
ontology definition: it has parameters, approval rules, an execution adapter,
and graph effects that can update the target, create related entities, change
operational state, or create/update/delete typed relationships.

The action editor separates operator-facing inputs from graph outcomes. Define
inputs such as `reason`, `subject`, or `message` in **Operator inputs**; Lodge
stores those as the action's parameter schema. Use **What happens** to map those
inputs into object fields, created objects, or relationships.

Existing actions can be opened from the entity type editor and updated in the
same guided action form. Stable action names are not edited inline; rename them
through a migration so automation, audit, and provenance references move
together.

Use graph effects for work that must be governed by the ontology rather than by
free-form writes. Effects are validated against the selected project's entity
and relationship type registry, and execution is recorded on the operation
run/event log with ontology provenance.

## Entity Resolution Recovery

Entity-resolution cycles persist their progress as they run. If a run fails,
retry the failed run rather than creating a replacement; the worker resumes
where it left off rather than starting over.

The resolution run monitor distinguishes waiting from execution and names the
seven stages: Prepare, Embed, Find pairs, Score, Decide, Merge, and Finish.
During long stages it reports the current operation, elapsed time, last update,
and completed/total records when the worker knows the denominator. A missing
denominator remains indeterminate instead of being presented as a guessed
percentage.

When an accepted merge is wrong, repair the decision from the resolution
surface. The repair separates the merged graph, records the correction, and
adds a cannot-link constraint so a later cycle does not repeat it. If the
repair itself was mistaken, restore that decision. Restore rejoins the graph
and preserves both actions in the audit history.

## Data Map

Ontology work lives in the Data Map workspace, created per project
from the workspace "+ New" menu. The `/admin/ontology-studio` route resolves
or creates the selected project's studio; legacy `/admin/entity-types`,
`/admin/entity-resolution`, and `/admin/ontology-*` URLs forward there with
their tab mapped. See the
[Data Map guide](../capabilities/ontology-studio.md) for the workspace
itself.

Setup's per-source contracts can restrict extraction to selected object and
relationship types, so a discovery source only extracts the vocabulary it is
trusted for. Leaving a scope empty means the source is unrestricted for that
dimension. Use **Manual graph write** in Setup to manually add ontology
objects or typed relationships; manual writes use the same project entity and
relationship type registries as automated extraction and are recorded through
the ontology projection boundary for provenance and audit.

### Table materialization runs

Materializing an approved DataTable mapping returns a durable run immediately
and continues in the background. The mapping panel reports the current phase
and row progress, remains safe to leave while work continues, and provides a
cancel action. **Runs** provides one project-wide view of extractions, table
materializations, resolution cycles, and projections: source and mapping
names, current-phase progress, output counts, failure details, and
cancellation for active runs. Repeating **Materialize now** while the same
mapping is queued or running reuses that run instead of starting a concurrent
one, and an identical rerun of an already-materialized mapping returns the
completed run without rewriting identical entities. Operators can request an
explicit forced rebuild when repairing graph state.
