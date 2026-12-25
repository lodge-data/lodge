# API Scope Matrix

Lodge has a granular permission system for **programmatic access** through API keys and service accounts. Cookie/JWT-authenticated requests (browser sessions) are NOT restricted by scopes; the matrix exists so an admin user who issues an API key for CI can grant only `read:projects` to that key, even though the same admin user can do anything from their own browser.

## Why

The threat model favors least-privilege for credentials that live in environment variables, CI secrets stores, and customer integrations. Those keys leak more often than passwords do, and a leaked admin-equivalent key has the entire blast radius of the admin's account. Scopes let the operator pre-narrow that radius.

## Scope vocabulary

```
read:users        List users and read user profile data.
write:users       Create, update, deactivate users.
read:projects     List and read project metadata + members.
write:projects    Create projects in the organization.
write:branches    Create branches and prepare commits in allowed projects.
merge:branches    Merge a committed branch into Main through Check & merge, where your role allows it.
read:documents    Read documents, chunks, and entities.
write:documents   Upload, update, delete documents.
read:entities     Read entities, relationships, ontology.
write:entities    Create, merge, delete entities + relationships.
read:resolution   Read resolution runs, candidates, and decisions.
write:resolution  Start, cancel, retry, resume, and adjudicate resolution.
read:models       Read model configuration, versions, runs, and compute availability.
write:models      Configure models, upload candidate versions, and start or cancel runs.
read:apps         Read App Workspace source, metadata, and publication state.
write:apps        Create and update App Workspace source, and publish or unpublish apps.
manage:external-apps  Register and manage externally hosted apps and their project data access.
manage:app-domains    Manage organization app destinations on verified custom domains.
read:connectors   Read connector configuration, status, and sync history.
write:connectors  Create, configure, rotate credentials for, and sync connectors.
read:pipelines    Read functions, automations, their runs, and agent tasks.
write:pipelines   Author functions, automations, and agent tasks; start and cancel runs.
read:input_requests   Read a project's setup state and the decision cards its agents posted.
write:input_requests  Set a project's setup goal and chosen AI, and post decision cards. Answering stays with signed-in people.
read:access           Read a project's access setup, drafted access changes, and who sees what.
write:access          Draft access changes for a person to approve. Approving stays with signed-in people.
read:audit        Read the audit log + admin reports.
admin:tenants     Provision, suspend, restore tenants.
admin:users       Admin-only user lifecycle (force-logout, etc.).
admin:scim        Manage SCIM mappings + drift report.
manage:keys       Create, rotate, delete API keys for self or others.
```

The catalog is intentionally compact. Adding new scopes is cheap (no migration — the column is JSONB and the runtime gate is string-equal); the matrix grows additively.

The publishing grants `manage:external-apps` and `manage:app-domains` are not
included in API-key presets and are unchecked on OAuth consent. A signed-in
administrator must explicitly grant either to an API key. External app
management remains confined to the key's permitted projects; custom-domain
routing requires an all-projects key and tenant-settings permission. Existing
keys and connections do not acquire either grant automatically.

## How it works

Every API-key request must match a reviewed public operation or one of the four exact SDK batch-read operations in `backend/api/auth/api_key_access.py`, and hold all scopes declared for it. Unpublished operations return 403 for both project-scoped and tenant-wide keys, including reads. The entity page and batch POST operations require `read:entities`. Browser sessions retain the route’s normal capability checks.

Each `api_keys` row has a `scopes` JSONB array. When a request authenticates via the key, the resolver populates `AuthUser.granted_scopes` with the list. Any endpoint that wants to enforce a scope declares:

```python
from backend.core.auth.scopes import require_scopes

@router.get(
    "/sensitive-data",
    dependencies=[Depends(require_scopes("read:audit"))],
)
def list_sensitive(...):
    ...
```

A request authenticated via an API key whose `scopes` doesn't include `read:audit` gets **403** with a structured error message. A request authenticated via a browser cookie/JWT (no `granted_scopes` populated) sails through — the matrix only narrows programmatic access.

## Merging into Main

`merge:branches` is a scope that no API-key preset includes. It lets a key start
the branch's Check & merge (`POST /api/admin/pipelines/branches/{branch_id}/merge`,
or `merge-runs` with `action: merge`), which runs the same readiness checks,
merge, verification and alerting as the button in Lodge. Every API key needs
it to merge, including a tenant-wide key; a key without it gets a 403 that tells the caller
to ask an operator to run Check & merge.

Only an administrator signed in to Lodge can grant it, at issuance or with
`PATCH /api/api-keys/{key_id}/scopes` (the **Merge to Main** checkbox in
**Admin > API Keys**). An API key calling those routes can remove the scope but
never add it, so an agent holding an administrator's key cannot grant itself a
merge. Each change writes an `api_key.scopes_changed` event with the scopes
before and after. A person approving an app through OAuth sees it checked by
default and can clear it. That approval is also made signed in to Lodge, never
by an API key, and it can only narrow the person's own role. The scope adds no project authority: the key's owner must
still hold `branch.write` on the branch's project, inside the key's project
allowlist and tenant.

The grant also governs work a key starts or writes inside Lodge. A chat sent with
the key, an agent task, automation (its steps, versions and triggers), operation
type or operational rule the key creates or edits, and a pipeline or operation
run it starts record the key in `origin_api_key_ids`, and so does anything
Lodge's agent starts while doing that work, including a goal's later
continuations. A run fired later by a schedule, trigger or rule inherits the keys
that wrote what it executes. Only inserts and edits of a row's content record a
key; starting, archiving or otherwise touching someone else's work does not. When that
agent asks to merge, every recorded key must hold `merge:branches` when it asks
(a rotated key answers through its successor; a revoked or expired one never
can). An OAuth connection's hourly refresh counts as a rotation, and its
current access key answers for the connection while the connection is still
approved and holds `merge:branches`. Work a signed-in person starts records nothing and merges as before; rows
written before this existed read as recorded by no key.

The API-key admin routes are tenant-confined: a tenant administrator lists,
grants, rotates and revokes only keys whose user or service account belongs to
their tenant, and cannot mint a key for another tenant's user or project. A
system administrator keeps the cross-tenant view.

## Service accounts

A service account (`backend/models/service_account.py`) carries a default scope list of its own. When an admin issues a new key for a service account, the key inherits the SA's defaults; the operator can narrow further at issuance time. At sign-in, the runtime gate uses the **intersection** of the key's scopes and the SA's scopes — a tighter SA policy supersedes a permissive key.

## Endpoints

```
GET   /api/api-keys/scopes                  Scope catalog (admin-only)
PATCH /api/api-keys/{key_id}/scopes         Replace a key's scopes (admin-only, validates vocabulary)
```

Unknown scope strings are rejected at PATCH time with **422** so a typo can't accidentally grant a permissive scope. The PATCH endpoint is itself `require_admin`-gated (no `require_scopes` dependency on it) so a key cannot elevate its own scopes.

## Operator notes

- **Empty scopes = restrictive default.** A newly issued key has `scopes=[]`. It can call any endpoint that doesn't declare a scope requirement (the `/me` family, the bare `/api-keys` listing for self, etc.) but every endpoint guarded by `require_scopes(...)` returns 403 until the operator grants the right scope.
- **Project-scoped writes are explicitly allowlisted.** Branch preparation, data setup, connector configuration and sync, App Workspace updates, and resolution controls require their matching write scope. Every other `POST`, `PUT`, `PATCH`, or `DELETE` remains denied before route dispatch.
- **Project-scoped keys never carry tenant administration.** Routes gated on a tenant capability, such as the all-connectors admin hub, refuse a project-scoped key even when its owner is a tenant administrator. The published automation routes (functions, pipelines, agent tasks, tabular mappings) are the exception by design: they admit a project-scoped key when its owner holds the route's tenant capability, and each confines the request to a project inside the key's allowlist. The same gate refuses the key on any operation missing from the public contract, so the owner's authority is reachable only through scoped, published operations. A key never exceeds its owner's authority and never reaches another project. Inside its allowlisted projects, a project-scoped key whose owner is an administrator acts with that administrator's project authority (as their browser session does), so a system administrator's one-project app connection can work in a project they are not a member of; it still reaches no other project and no administration surface.
- **Connector OAuth stays in the browser.** A key cannot start or complete a provider authorization. After a person authorizes the connector in Lodge, the key can configure it, rotate non-OAuth credentials, trigger syncs, and read sync history. A key with `write:connectors` can disconnect a connector it owns the connection for (`DELETE /api/connectors/{connector_id}`, branch-safe); purging a connector's data remains browser-only.
- **Endpoint declarations validated at app startup.** A typo in a `require_scopes("readd:users")` declaration raises `ValueError` immediately; the app refuses to start rather than admit a misconfigured gate.
- **No cookie-side enforcement.** This is intentional. A user who logs in through their browser and clicks around the admin panel is using session cookies + role-based admin gates; scopes are for the keys they hand to scripts.

## Where to read more

- `backend/core/auth/scopes.py` — vocabulary + runtime gate
- `backend/models/api_key.py` — `scopes` column on the key row
- `backend/models/service_account.py` — `scopes` default for the SA
- `backend/api/api_keys.py` — catalog GET + PATCH endpoints
- `backend/migrations/versions/0149_api_key_scopes.py` — schema
