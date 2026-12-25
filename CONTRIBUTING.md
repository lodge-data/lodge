# Contributing to Lodge

Thank you for considering a contribution. Lodge is built for teams that need to
turn fragmented data into governed operational context: connected sources,
shared models of the world, analysis, workflows, decisions, and AI-assisted
operations. Every careful fix helps make that path easier for the next operator,
builder, and maintainer.

You do not need to arrive with a giant feature. Documentation fixes, unclear
error messages, reproduction cases, missing tests, and small UI polish are all
valuable. If you are new to the project, start with issues labeled
`good first issue` or ask a question on an existing issue before spending a lot
of time on an implementation.

## Ways to help

- Improve docs where setup or operating steps are confusing.
- Add tests around behavior you just learned or debugged.
- File focused bug reports with logs, versions, and reproduction steps.
- Build connector improvements for sources you actually use.
- Review security-sensitive changes with a careful eye for tenant isolation,
  credential handling, and data exposure.

Please be patient with maintainers and other contributors. Lodge has real users
and real data-risk stakes, so review may be deliberate rather than instant. All
contributors are expected to follow the [Code of Conduct](CODE_OF_CONDUCT.md)
and the [Trademark Policy](TRADEMARK.md).

## Contributor License Agreement (CLA)

By submitting a pull request to Lodge, you confirm that you have the right to
contribute your changes under the repository's Apache-2.0 license. For larger
contributions, maintainers may ask you to confirm our standard Apache-style
Individual or Corporate Contributor License Agreement (CLA) during review so
Lodge Labs, Inc. can continue shipping both the Apache-2.0 Open Core and
commercially licensed Enterprise distributions cleanly. You retain copyright
ownership of your contributions.

## How a pull request gets merged

The public repository, `lodge-data/lodge`, is generated from a private monorepo
that Lodge Labs maintains. Pull requests are never merged directly on the public
repository, because the next sync would overwrite them. This is what happens to
yours:

1. You open a pull request against `main`. CI runs, and a maintainer reviews it
   there.
2. When it is accepted, a maintainer applies your change to the private
   monorepo and runs the full test suite. The commit credits you with a
   `Co-authored-by` line.
3. The next sync publishes the change to `main` on the public repository.
4. The maintainer closes your pull request with a link to the commit that
   contains it.

A closed pull request with that link was accepted, even though GitHub shows it
as closed and not merged. Public commits may group several changes together.

## Branch and commit conventions

- Create a feature branch off `main`: `<type>/<short-description>`
  where type is `feat`, `fix`, `refactor`, `chore`, `docs`, `test`, or `ci`.
- Write commits in conventional-commit format: `<type>(<scope>): <description>`.
  Examples: `feat(admin): add broadcast messages`, `fix(scheduler): handle invalid cron`.
- Keep commits small and focused. Prefer many small commits over one large one.

## Pull requests

- Work on a branch in your fork and open the PR against `main`.
- The PR description should describe what the change does and why it matters
  for the product, not the development process that led to it.
- Before opening a PR, run focused checks for the areas you changed:
  - Backend: `uv run --no-project --python 3.12 --with-requirements backend/requirements.lock --with-requirements backend/requirements-dev.txt pytest -q <test paths>` and `ruff check <changed python files>`
  - Frontend: `cd frontend && npm run typecheck && npx vitest run <test paths>`
  - Compose: `docker compose -f docker-compose.core.yml config --quiet`
- Include test coverage and documentation updates where relevant.
- If a maintainer asks for changes, assume the goal is to protect users and
  future contributors, not to make the process harder. Ask for clarification
  whenever a review note is unclear.

## Repo layout

- `backend/` — FastAPI API, SQLModel models, Alembic migrations, Dramatiq
  workers, and domain modules. Configuration lives under `backend/config/`.
- `frontend/` — React + Vite web application.
- `services/` — Sidecar and runtime services (`realtime/`, `edge/`,
  `lodge_model_runner/`, `lodge_model_serving/`, `lodge_runner_host/`).
- `oss/` — Standalone open-source Python packages installed from source by the
  backend (see `oss/README.md`).
- `packages/` and `sdks/` — Shared packages and generated/handwritten client
  SDKs.
- `docs-site/` — the Docusaurus site at https://docs.lodgelabs.ai.
  Markdown content lives in `docs/`; `docs-site/` only owns the shell,
  sidebar, theme, and deployment workflow.
- `frontend/public/branding/` and `frontend/public/favicon/` — web app
  brand assets and favicons.
- `docs-site/static/img/` — copies of the Lodge wordmark and favicon set
  used by the Docusaurus shell, with brand tokens in
  `docs-site/src/css/custom.css`. Update app and docs brand assets together
  on a brand change.

## Adding an audit event

1. Pick a name in the form `<subject>.<action>` (e.g. `user.create`,
   `backup.scheduled`, `retention.purge`). Names should be lowercase
   with dots separating levels.
2. Call `record_event` from the place the action happens:

   ```python
   from backend.core.ops.audit_log import record_event

   record_event(
       session=session,
       event_type="my_subject.my_action",
       actor=user,               # AuthUser if available
       target_type="document",   # optional
       target_id=str(doc.id),    # optional
       ip_address=request.client.host if request.client else None,
       user_agent=request.headers.get("user-agent"),
       details={"key": "value"},  # no secrets or PII
   )
   ```

3. Never pass passwords, API keys, bearer tokens, or raw request bodies
   in `details`. The audit log is queryable by any admin.
4. `record_event` is fire-and-forget — it catches its own exceptions and
   never blocks the calling request.
5. Events with at least one configured and enabled destination are also
   streamed via HMAC-signed HTTP POST; you don't need to do anything
   extra to enable that.

## Adding a connector

Most new connectors implement the `Source` ABC directly under
`backend/core/connectors/sources/`. Simple REST + bearer-token sources
can usually subclass `HttpJsonSource`; more complex file, database,
live-stream, or multi-table sources should follow the native-source
patterns in the contributor-facing
[connector authoring guide](docs/connectors/authoring.md), which includes
the copyable tested template and the runtime, purge, downstream-write,
secrets, and tenant-isolation contracts.

A connector change usually lands in:

- `backend/core/connectors/sources/<name>.py`.
- An OAuth provider entry in `backend/core/connectors/oauth/providers.py`
  if the connector uses OAuth2.
- A logo entry in `frontend/src/modules/admin/connectors/ConnectorLogo.tsx`
  and a tagline in `AddConnectorDialog.tsx`. The drift test at
  `backend/tests/unit/pipelines/test_connector_frontend_assets.py` fails CI
  if either is missing.
- A setup guide at `docs/connectors/<name>.md`. Cover prerequisites
  (accounts, scopes, IAM roles), credential creation, the connector
  fields in the admin UI, and troubleshooting. The drift test at
  `backend/tests/unit/pipelines/test_connector_docs.py` fails CI if the doc
  is missing — see the `DOC_ALIASES` table in that file when the
  filename can't match the `connector_type` 1:1.
- A unit test file mocking the vendor API — at the `requests` layer
  via `responses` for adapter-backed connectors, or at boto3/SDK
  client level for native ones.

## Adding a scheduled task

1. Write a handler in `backend/core/ops/tasks/<task_name>.py` that
   takes a `Session` and returns `None`:

   ```python
   def run_my_task(session: Session) -> None:
       # do the work; raise on failure
       ...
   ```

2. Register it in `backend/core/ops/scheduled_tasks.py::_build_registry`:

   ```python
   PeriodicTask(
       name="my_task",
       description="What this does",
       cron=_resolve_cron("0 5 * * *", settings.my_task_cron),
       handler=run_my_task,
       enabled=settings.my_task_enabled,
   ),
   ```

3. Add config fields under `backend/config/` so operators can override
   the schedule via env vars.
4. Write a unit test in `backend/tests/unit/operations/test_scheduled_tasks.py`
   that mocks the session and verifies the handler is called.
5. Document the new task in `docs/operations/operating.md` under "Scheduled tasks".

## Adding a new workspace type

Workspaces (network, document, spreadsheet, transform, operations,
automation, and publication) are registered modules in
`backend/core/registry/`. Adding a new one follows a single checklist
enforced by `backend/tests/contracts/registry/test_workspace_module_contract.py`
and `backend/tests/unit/apps/test_asset_kind_frontend_parity.py`.

The short version:

1. Define the SQLModel + add the `AssetKind` enum value.
2. Create a Pydantic state schema in
   `backend/core/registry/state_schemas.py` (extend `_PermissiveBase`).
3. If agent-controllable: add a `WorkspaceCapability` and the agent
   query/control tool classes.
4. If publishable: add a `PublishAdapter` and a `snapshot_*` recorder.
5. Create `backend/core/registry/workspaces/<your_workspace>.py`
   wiring all the above into a `WorkspaceModule` instance.
6. Add the module to
   `backend/core/registry/workspaces/__init__.py` and the
   `_build_entries()` tuple in
   `backend/modules/assets/registry.py`.
7. Extend the `WorkspaceKind` Literal in
   `backend/models/conversation.py`.
8. **Mirror the new `AssetKind` on the frontend** — three places:
   - Add the literal to the `AssetKind` type union in
     `frontend/src/modules/workspace/api.ts`.
   - Add an entry to `ASSET_KIND_META` in
     `frontend/src/modules/workspace/assetKindMeta.ts` with Icon,
     displayName, badgeClass, accentTextClass, accentBgClass,
     detailPath (must match the registry's `route_template`), and
     chatKind. Without these the asset catalog renders rows of this
     kind as "Unknown" with a broken click-through.
   - If the new kind has distinctive iconography, add a sketch case
     in `frontend/src/modules/workspace/AssetThumbnail.tsx` so the
     thumbnail doesn't fall back to the generic kind icon.
9. Add an icon entry to
   `frontend/src/modules/workspace/iconRegistry.ts` and a hub page
   React component for the workspace's `hub_page_key`.
10. `pytest backend/tests/contracts/registry/test_workspace_module_contract.py
    backend/tests/unit/apps/test_asset_kind_frontend_parity.py -v` must
    pass. The second test catches the frontend gap from step 8 —
    don't skip it.

You should NOT need to touch the snapshot resolver, publish service,
agent context builder, or manifest endpoint — those all loop over the
registry.

## Adding a new admin page

1. Create a backend endpoint in `backend/api/admin_<feature>.py` behind
   `Depends(require_admin)`.
2. Register the router in `backend/main.py::register_api_routers`.
3. Create the frontend component in
   `frontend/src/modules/admin/Admin<Feature>.tsx`.
4. Add the route to `frontend/src/App.tsx`.
5. Add the sidebar entry to
   `frontend/src/components/layout/AdminSidebar.tsx`.
6. Run `prettier --write` on the new `.tsx` file before committing.

## Style

- Python: use `ruff` for linting and formatting (see `pyproject.toml`).
- TypeScript/React: use `tsc` (`npm run typecheck`), `eslint`, and `prettier`
  for formatting.
- Public CI (`.github/workflows/ci.yml`) runs open-core boundary/setup tests,
  targeted `ruff` checks, frontend typecheck + auth tests, and Community
  Compose validation on every PR.
- No emojis in code, commits, or docs.
- Keep functions small and focused. Prefer explicit over implicit.
- Handle errors at the right layer; don't swallow exceptions silently.

## Reporting security issues

See [SECURITY.md](SECURITY.md). Do not open a public GitHub issue for
vulnerabilities.
