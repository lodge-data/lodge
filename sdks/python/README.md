# `lodge-sdk` — Python client for the Lodge HTTP API

Hand-written Python client for the Lodge HTTP API, the twin of the TypeScript SDK at `sdks/typescript/`: a core (`LodgeClient`, `ApiError`) plus the same four project-scoped namespaces, `ontology`, `operations`, `assets` and `network`, method for method in snake_case.

## Install

The package is not on PyPI. Install it from a clone of the Lodge repository:

```bash
pip install ./sdks/python
```

Or straight from git:

```bash
pip install "git+https://github.com/lodge-data/lodge.git@main#subdirectory=sdks/python"
```

## Usage

```python
from lodge_sdk import LodgeClient, ApiError

with LodgeClient(
    base_url="https://lodge.acme.example",
    api_key="exk_...",
    tenant_id="acme",  # required for admin endpoints in multi-tenant SaaS
) as client:
    try:
        projects = client.get("/api/projects")
    except ApiError as exc:
        print(exc.status, exc.body)
        raise
```

The core also gives low-level shortcuts (`client.get/post/put/patch/delete(...)`) for a route no namespace covers yet. Paths include the `/api` prefix; `base_url` is the host root.

## What's where

```
sdks/python/
├── pyproject.toml             # setuptools build, declares httpx + dev deps
├── lodge_sdk/
│   ├── __init__.py            # Public surface
│   ├── client.py              # LodgeClient — sync httpx wrapper
│   ├── errors.py              # ApiError
│   ├── py.typed               # PEP 561 marker so consumers get types
│   ├── ontology.py            # Twin of the TypeScript ontology module
│   ├── operations.py          # Twin of the TypeScript operations module
│   ├── assets.py              # Twin of the TypeScript assets module
│   ├── network.py             # Twin of the TypeScript network module
│   └── access.py              # Twin of the TypeScript access module
├── tests/
│   ├── test_client.py         # Smoke + low-level request/error tests
│   ├── test_ontology.py
│   └── test_namespaces.py     # operations, assets, network
└── README.md
```

## Access changes

`client.access(project_id)` reads a project's access setup, drafts a change for
a person to approve, and checks who would see what before asking. A draft
changes nothing. A person approves, rejects or reverts it in Lodge, so the SDK
has no method for those, and an API key cannot call them.

```python
access = client.access(project_id)
setup = access.get_setup()
draft = {"title": "Coaches see their own athletes", "operations": operations,
         "idempotency_key": "coach-scope-1"}
check = access.validate_change(draft)
change = access.draft_change(draft)
# Read it again until change["preview"]["status"] == "succeeded", then spot check.
theo = access.explain_change_for_person(change["id"], "user", theo_id)
# After a person approves, confirm live access matches the preview.
live = access.who_sees_what(view="summary", change_set_id=change["id"])
```

See [docs/api/sdks.md](../../docs/api/sdks.md#access-changes).

## Adding a surface

Nothing here is generated. Add the method to the relevant namespace module,
then mirror it in the TypeScript module of the same name so the two SDKs keep
matching method for method.

## Auth

| Mechanism | When |
|---|---|
| `api_key="exk_..."` | Server-side scripts, CI, integrations. The SDK sends `Authorization: Bearer exk_...` on every request. |
| Cookie | Same-origin browser context (rare for Python). Pass an `httpx.Client(cookies=...)` via `transport=...` if you need it. |

A backend acting for one of your app's users with that user's own token
(Supabase, Auth0, Clerk, Firebase Auth, Cognito, OpenID Connect, or your own
identity provider) reads through the app registered in **Apps & API access**:

```python
from lodge_sdk import LodgeAppClient

with LodgeAppClient(
    base_url="https://lodge.example.com",
    app_id="lapp_...",
    token_provider=lambda force_refresh: user_access_token,
) as lodge:
    page = lodge.ontology().list_entities(entity_type="athlete", limit=50)
```

A refused token is asked for again with `force_refresh=True` and the read
retried once.

`tenant_id` becomes the `X-Tenant-Id` header on every request — required for admin endpoints in multi-tenant SaaS deployments.

## Errors

`ApiError(status, message, body)` is raised on any non-2xx response.
The `body` is the parsed JSON, usually FastAPI's `{"detail": str}`
shape. Timeouts surface as `ApiError(504, ...)` so callers can branch
on status uniformly without catching `httpx.TimeoutException`
separately.

`ApiError.code` is the server's machine-readable error code
(`detail.code`) and `ApiError.retry_after` its retry hint in seconds (the
`Retry-After` header); branch on those, not on the message. Summary reads
(`query_entities_time_series_summary`, and `get_entities_time_series_snapshot`
with `history_summary`) retry a 429/502/503/504 for up to two minutes,
honoring `Retry-After`. A `summary_projection_unavailable` response is raised
immediately because retrying cannot make it available. Tune it with
`client.ontology(project_id, summary_retry=SummaryRetryPolicy(...))`.

## Projected ontology snapshots

`client.ontology(project_id).list_entities(...)` can return static entity
properties and selected temporal values in one governed page. Pass
`snapshot_as_of` with a timezone and use `snapshot_fields` when only some of
the projected `fields` are temporal. Omitting `snapshot_fields` retains the
compatible behavior of reading every projected field at the snapshot time.

## License

Apache-2.0.
