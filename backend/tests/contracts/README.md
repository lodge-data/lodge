# Sacred Contract Tests

This directory holds Lodge's sacred architecture drift guards.

These tests are different from ordinary behavior coverage. They are meant to
fail when a new API route, registry item, connector, workspace, projector,
lineage emitter, pipeline border, ontology path, or access/compliance surface is
added without declaring and proving how it participates in the architecture.
Treat failures here as design feedback, not test noise.

`architecture/test_agent_instruction_contract.py` ties every public method and
reviewed method exclusion to a canonical instruction topic. MCP serves those
document sections directly, including product capabilities whose controls are
deliberately outside the public API. Source fingerprints force a documented
review when the associated handlers or selected access/library/app policy
sources change. The check detects edits, additions and removals; a new handler
must also belong to its topic's reviewed source set. Run it with
`python3 scripts/check-agent-instructions.py`, also included in
`scripts/check-public-sdks-sync.sh`. After reviewing and correcting a topic's
docs, record it with `--record <topic> --reason '<what was verified>'`.
The route-exposure and generated-SDK gates remain separate checks. Runtime
documents must also be explicitly included by `Dockerfile.dockerignore`, the
archived candidate context and the backend release inputs. Run
`bash scripts/check-guidance-build-context.sh` to check the actual Dockerfile
with Docker BuildKit's `CopyIgnoredFile` validation; repository-file presence
alone does not prove the image can copy it.

The frontend completeness scanner derives only project-family write exclusions
from the shared manifest. Read-only and platform-admin exclusions remain in the
global instruction contract; they do not need a frontend call to be valid.
Within the frontend scanner's scope, removed calls and routes still fail the
stale-exclusion check. The focused local planner derives instruction source
patterns from that same manifest and schedules exposure, guidance and SDK
reference contracts together.

Agent data-access boundaries are exercised by
`agent/test_access_role_boundaries.py`: denied app reads, direct chat calls,
SQL and Python staging, protected search identities and properties, API-key
operations, unknown tools, and SDK calls after permission revocation. Positive
controls keep authorized app reads and shell-backed governed queries working.
Adjacent contracts cover original attachment downloads, field classifications,
branch-filtered SQL catalogs, administrator demotion, and disabled users.
The tool-domain inventory rejects new tools without reviewed authority entries.
Tool discovery requires reviewed domain capabilities; runtime dispatch rechecks
current authority. Shell permission enables computation and does not grant data
access. Raw readers require full visibility; narrower callers use governed reads.

The required local release gate runs the access/agent contracts followed by
semantic bypass mutations:

```bash
make test-access-boundaries
```

Run it sequentially in an isolated workspace with a dedicated test database.
The PR test planner selects this gate for access and agent changes, and the
manual hosted backend workflow runs the same contracts and mutations. To run
only the semantic mutations through the backend environment:

```bash
./scripts/dev-local-env.sh -- uv run --no-project --python 3.12 \
  --with-requirements backend/requirements.txt \
  --with-requirements backend/requirements-dev.txt \
  python scripts/security/verify-agent-access-boundaries.py --evidence-dir /tmp/lodge-access-mutations
```

Every selected baseline must pass. Removing an enforcement decision must fail
its attack assertion; collection, syntax, and fixture failures do not count as
coverage. Structured pytest evidence must identify an AssertionError raised in
the selected test's call phase. The script restores each source file and
preserves complete logs plus the structured evidence. Credential contracts
also cover revocation, expiry, rotation, frozen keys, reduced project/scopes,
and deactivated service accounts, with valid-credential positive controls.
These checks prove the covered cases and detect missing reviewed guards; they
are not a mathematical proof that every possible bypass is impossible.

Use this suite when changing shared architecture:

```bash
./scripts/dev-local-env.sh -- bash -c 'TEST_DATABASE_URL="${TEST_DATABASE_URL:-$LODGE_TEST_DATABASE_URL}" uv run --no-project --with-requirements backend/requirements.txt --with-requirements backend/requirements-dev.txt pytest backend/tests/contracts -q'
```

For focused PR verification, run the touched contract subset plus any adjacent
contract class. Examples:

```bash
# API routes, access gates, project policy, event emission, and boundary helpers
./scripts/dev-local-env.sh -- uv run --no-project --with-requirements backend/requirements.txt --with-requirements backend/requirements-dev.txt pytest \
  backend/tests/contracts/architecture/test_api_surface_inventory_contract.py \
  backend/tests/contracts/access/test_project_access_ast_contract.py \
  backend/tests/contracts/compliance/test_project_policy_contract.py \
  backend/tests/contracts/events/test_domain_event_registry_contract.py \
  -q

# Registry/workspace/asset capability changes
./scripts/dev-local-env.sh -- uv run --no-project --with-requirements backend/requirements.txt --with-requirements backend/requirements-dev.txt pytest \
  backend/tests/contracts/registry \
  backend/tests/contracts/agent/test_workspace_capability_contract.py \
  -q
```

DataTable storage engines are held to parity by `tables/`: every key table path
(create, append, upsert, replace, version reads, SQL, export, rollback,
re-ingest, branch copy and merge, delete) runs under both the native and the
Iceberg engine, every `DataTable(...)` in product code must choose its engine,
and no code may reassign `storage_format`. A table feature built against one
engine fails here instead of in the deployment that enables the other.

```bash
./scripts/dev-local-env.sh -- uv run --no-project --with-requirements backend/requirements.txt --with-requirements backend/requirements-dev.txt pytest backend/tests/contracts/tables -q
```

Branch merges have a behavioral sacred gate beside these drift guards:
`backend/tests/acceptance/branches`, run with `make test-branch-sacred`
(docs/project-branches.md, "Release gate").
`architecture/test_branch_sacred_gate_contract.py` keeps it from being skipped.

Some contract files use database fixtures or testcontainers. On Mark's Mac, use
the host-native dev database wrappers by default; only run Docker-backed
contract slices when the Docker context/socket is intentionally configured.

Subdirectories:

- `access/`: project role and group-inherited access guards across primary
  project surfaces, including AST guards that keep routes using blessed project
  access front doors instead of hand-rolled checks, and the tenant write-stamp
  guard that pins the `TenantMixin` `before_insert` hook (a missing `tenant_id`
  inherits the ambient request tenant instead of persisting NULL) plus the
  worker broker's per-message tenant reset.
- `agent/`: agent tool registry, loop, manifest, and workspace capability guards.
- `architecture/`: API boundary guards that discover route decorators from
  code, require every route to appear in `api_surface_inventory.json`, and make
  every protected route declare explicit `proof_helpers` for access, policy,
  user scope, tenant scope, domain events, provenance, auth protocols, internal
  tokens, and capability tokens. The blessed direct and shared boundary helpers
  live in `api_surface_boundary_helpers.py`; shared helpers must prove their own
  lower-level gates. Also holds the read-route safety guard: no `GET`/`HEAD`/
  `OPTIONS` handler may reach an email send, so rendering a page can never
  deliver mail that cannot be recalled.
- `compliance/`: project policy guards that keep IRB, consent, export-control,
  and related gates flowing through `ProjectPolicyOperation` rather than
  ad-hoc booleans or stringly-typed checks.
- `connectors/`: connector registry, preview, output-kind, and manifest guards.
- `events/`: domain event registry guards that keep event names, webhook
  options, and emission helpers centralized.
- `frontend/`: navigation and product-surface drift guards for critical admin
  pages and other frontend architecture contracts.
- `lineage/`: lineage capability, emitter manifest, locator-granularity,
  manual citation, and trace guards.
- `ontology/`: ontology asset contracts, projector registry, projection envelope,
  locator-granularity, identity resolution, pipeline border, and end-to-end
  path guards.
- `pipelines/`: managed-pipeline execution and connector-trigger guards.
- `registry/`: asset/workspace module, manifest, snapshot, and capability matrix guards.

When adding new critical architecture, add the smallest contract that proves it
cannot be bypassed. Prefer AST/registry/inventory contracts for architectural
rules such as "all emissions go through the domain event registry" or "all API
routes use the project policy helper"; use behavior tests for one-off endpoint
responses.

## Project-branch background work

Project branch isolation applies to queued and recovered work, not only HTTP
requests. Queue messages do not inherit request context, so the worker broker
stamps the selected branch on every message and restores that exact scope before
an actor runs. Recovery tasks deliberately sweep Main and every active branch;
they must enter one exact scope before reading or changing project-owned rows.
An actor's explicit branch argument is audit metadata, not permission to switch:
it must match the broker-restored scope or the worker rejects the message.

## Exact scope governs enumeration, not id resolution

Tables in `EXACT_BRANCH_SCOPE_TABLES` are symmetrically excluded: Main sees only
Main rows, a branch sees only its own, and neither sees the other. That is the
right rule for enumerating project content. It is the wrong rule for acting on a
row by id, because the surfaces that hand an operator an id — the agent SQL
tool's views, the operation control tool's `list` action — enumerate across
branches. A row that can be seen but not acted on is a phantom that cannot be
cleared from either side.

Governed ontology operation runs therefore resolve by id across branches
(`load_operation_run`), and the mutation is then applied inside the run's own
recorded checkout (`in_recorded_scope`). Finding a row and acting on it are
separate concerns, and only the first crosses scopes.

Two consequences worth stating outright:

- A decision taken by id acts in the run's **recorded** scope, including Main.
  A caller standing in a branch executes a Main run for real, external effects
  included. This is not new authority — the same caller reaches the same run by
  dropping the branch header, and project role is the boundary either way — but
  "work done in a branch stays in the branch" does not constrain a decision
  taken by id.
- A loader that bypasses the branch predicate must restate the tenant predicate
  the ORM boundary would otherwise carry. `load_operation_run` joins the project
  and requires the two tenants to agree, because `run.tenant_id` is copied from
  the target entity rather than the project and is trusted downstream as a
  tenant filter in its own right.

Every module using `include_all_project_branches=True` must appear in
`CROSS_BRANCH_LOOKUP_MODULES` with a reviewed reason; the access contract
asserts set equality against the codebase.

`ASYNC_ACTOR_BRANCH_POLICIES` is the exhaustive reviewed inventory of Dramatiq
actors. Adding an actor without declaring whether it is routed, discovered from
an exact control-plane identifier, branch control, or Main-only fails the access
contract. Raw SQL against branch-owned tables must also include an exact
`project_branch_id` predicate. These guards prevent a new worker,
retry, scheduler, recovery task, or SQL fast path from silently falling back to
Main or observing another branch.
