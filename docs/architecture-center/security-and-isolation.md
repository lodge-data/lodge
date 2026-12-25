---
title: Security and isolation
description: Understand Lodge authentication, tenant scope, project authorization, public capabilities, and secrets.
---

# Security and isolation

Lodge applies layered controls: deployment boundary, authenticated tenant, project membership, operation capability,
resource policy, and physical storage scope. No single client field establishes authority.

## Authentication and tenant context

Supported deployments may use local credentials, OIDC, SAML, passkeys, MFA, or service credentials. After
authentication, Lodge binds the request to a user and tenant. Tenant context is carried through protected domain and
storage operations.

## Database roles and identity settings

The application connects to Postgres as a non-owner runtime role (`lodge_app`) that holds only row privileges:
`SELECT`, `INSERT`, `UPDATE`, and `DELETE` on tables, sequence use, and function execution. It owns no table, so it
cannot alter the schema or exempt itself from a row-level security policy, and it is never granted `TRUNCATE`,
which row-level security does not govern. Migrations run as the schema owner through `LODGE_DATABASE_MIGRATION_URL`.

Every transaction carries the caller's identity as transaction-local settings: `lodge.tenant_id`,
`lodge.principal_kind`, and `lodge.principal_id`. They are written before the first statement of each transaction and
rewritten whenever the request or job context changes, so a later transaction on the same pooled connection starts
empty rather than inheriting a previous caller's identity. Worker jobs carry their tenant and run with no principal.
Because any statement in the transaction could otherwise rewrite them, user-authored SQL (transforms and the agent's
SQL tool) is refused if it calls `set_config`.

A few runtime operations need owner privileges: creating and dropping per-asset tables, creating vector collections,
truncating transient materialization scratch tables, and refreshing planner statistics. Each is a `SECURITY DEFINER`
function that validates its arguments, pins its `search_path` with the caller's temporary schema last, runs inside the caller's transaction, and is executable
only by the owner and the runtime role. User-authored SQL always runs as the runtime role. `VACUUM`, `REINDEX`,
`CHECKPOINT`, and backups use a short-lived owner connection whose call sites are pinned by an access contract test.

## Project authorization

Routes verify project membership and the capability required for the requested read, write, export, publication,
ontology, application, or administrative action. A resource that is absent from the caller's visible scope is not
returned merely because its UUID is valid.
Project read is also enforced by Postgres: record tables carry a row-level policy that returns a row only to a caller
who can read its project, so a query that omits the route check still cannot cross projects.

## Object storage

Tenant-scoped storage prefixes physical object keys by tenant and refuses unscoped access. Storage-limit enforcement
uses physical usage from that scope. Signed or public capabilities are bounded to their intended object and lifetime.

## Public signup capabilities

Lodge Free verification links are random mailbox capabilities stored only as hashes, rate-limited by email and source
address, and time-limited. Opening the link shows a no-side-effect confirmation page to resist email scanners.
Successful confirmation consumes the capability and issues a separate single-use password setup token.

## Secrets

Provider, connector, email, and service credentials use secret-aware configuration paths. They must not appear in
ordinary API responses, project data, application source, logs, or client-side environment variables.

## Model and tool execution

The selected model does not determine authorization. Tool calls execute through server-side capability and policy
checks. Tenant model overrides and token allowances are enforced before provider dispatch and recorded after measured
usage.

## Deployment controls

Private deployments can add enterprise identity, network segmentation, egress restrictions, customer-managed provider
credentials, retention, backup, disaster recovery, and compliance controls. Those deployment features do not weaken
the tenant and project boundaries described above.
## Registered-runner live inference

A runner bearer token supplies only its registered tenant identity. Live claims
lock a waiting request in its exact branch and restore only that request's saved
initiating person through the governed reader. The private serving admission and
current model/source access are checked before and after input retrieval. A
runner cannot substitute another tenant, version, input hash or lease.

Local execution binds the approved artifact, runtime metadata, full manifest and
frozen environment hashes. A fallback first revokes the local attempt, then
rechecks current signed access, model identity and Azure budget. Completed bytes
are stored before disclosure, and current reader checks still apply. Cancellation
and late completion serialize on the request row so a cancelled or completed
request cannot be overwritten by a stale attempt.

Packed graph and viewer-analysis admissions observe every source statement in
their own project, including repeated writes in one transaction. The private
journal appends once per affected project and statement, including bulk writes;
PostgreSQL rollback restores the prior clock. Commit preserves the final clock,
and project-scoped compaction retires earlier versions without rewriting a hot
transaction row. Runtime readers cannot inspect or advance the private journal.

Migration 0754 builds the project clock index concurrently before its atomic
constraint/function cutover. Both cutover and downgrade have a 250ms lock wait
and a 5s statement deadline; interruption leaves the previous clock intact and
can be retried. Downgrade deduplicates the private version journal to its latest
event per transaction and restores the earlier constraint and identity epoch.
A large journal can exceed the downgrade deadline; retry after ordinary
compaction rather than extending blocking DDL waits.
