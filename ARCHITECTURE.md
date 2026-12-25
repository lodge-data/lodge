# Lodge Architecture

Lodge is an operational data and AI platform built as a single monorepo. This document maps how the system is structured, where security and open-core boundaries are enforced, and how data moves from external sources through governed branches into human-approved actions.

![Lodge system architecture](docs/images/lodge-architecture.svg)

---

## 1. Monorepo Layout

| Path | Responsibility |
|---|---|
| `backend/` | FastAPI HTTP/MCP server, Dramatiq background workers, scheduler, Alembic migrations, ontology/branching/permission engines |
| `backend/enterprise/` | Commercial extensions: OIDC and SAML sign-in, SCIM, tenant administration, custom domains and branding, quotas and usage metering, cost and billing reports, managed-deployment monitoring |
| `frontend/` | React + TypeScript workbench SPA (Operations Control, Ontology Studio, Automation Builder, App Studio, Documents, Network Analysis) |
| `packages/` | Shared workspace packages: `@lodge/cli` (`packages/cli`) and the WebGL/GPU graph renderer (`packages/gpu-graph`) |
| `services/` | Sidecars: Hocuspocus realtime editing (`services/realtime`), and for full production topologies the UNO document bridge (`services/uno`), GPU model runner host (`services/lodge_runner_host`) |
| `sdks/` | TypeScript (`sdks/typescript`) and Python (`sdks/python`) client SDKs |
| `oss/` | Standalone Apache-2.0 libraries extracted from Lodge's core (`lodge-verbatim`, `lodge-egress`, `lodge-linkage`, `lodge-mutation-gate`) |
| `scripts/` | Verification harnesses, architecture checkers, security scanners, and local workspace tooling |
| `docs/` | Technical architecture, API, authorization, and operator documentation |

---

## 2. Backend Layered Architecture

`backend/` enforces a strict four-layer dependency hierarchy checked in CI by [`scripts/check_architecture.py`](scripts/check_architecture.py):

```text
backend/api/         HTTP & MCP transport layer (request parsing, boundary auth, response schemas)
      │
      ▼
backend/modules/     Domain orchestration (ontology, project_branches, permissions, pipelines, tables, apps)
      │
      ▼
backend/core/        Foundational primitives (auth, access, db, storage, sandbox, connectors, egress, enterprise_hooks)
      │
      ▼
backend/models/      SQLModel persistence schemas & invariants
```

Lower layers must not import upward into `backend/api/`. Any new cross-layer import fails `python3 scripts/check_architecture.py`.

---

## 3. Open-Core vs. Enterprise Boundary

Lodge separates open-core code from commercial enterprise extensions physically rather than only by runtime feature flags:

- **Single bridge:** [`backend/core/enterprise_hooks.py`](backend/core/enterprise_hooks.py) is the only module outside `backend/enterprise/` permitted to import from `backend.enterprise.*`.
- **Community mode:** When `LODGE_EDITION=community` is set or `backend/enterprise/` is absent, `enterprise_enabled()` returns `False`. Core uses community fallbacks for middleware, optional enterprise routers, custom domains, and quotas.
- **Automated enforcement:** [`backend/tests/contracts/architecture/test_open_core_boundary_contract.py`](backend/tests/contracts/architecture/test_open_core_boundary_contract.py) verifies both:
  1. Zero direct `backend.enterprise` imports exist anywhere in non-test core code (AST check).
  2. `backend.main:app` can be constructed in a clean subprocess with `backend.enterprise` blocked via `sys.meta_path`, with core routes registered and enterprise routes absent. This test does not start a database or the full stack.
- **Access control lives in core:** Multi-user auth, RBAC, ABAC, security markings, Postgres RLS, copy-on-write project branches, operational actions, approvals, connectors, and permission-aware agents are all part of open core. `backend/enterprise/` holds OIDC and SAML sign-in, SCIM provisioning, tenant administration, custom domains and branding, quotas and usage metering, cost and billing reports, SOC 2 evidence and control reports, export-control, FERPA and IRB administration, audit-log delivery to a SIEM, and managed-deployment monitoring.
- **Core code that needs a license to use:** The checks that act on data (`backend/modules/compliance/`: export controls, FERPA, IRB, consent, sensitive-data scanning), a person's data export and deletion, the audit log, and Stripe billing (`backend/modules/billing/`) are Apache-2.0 code in core, and the checks run in every edition. The admin endpoints for data export, deletion and the audit log check for an Enterprise entitlement and return 403 in the Community edition.

---

## 4. Data, Storage & Execution Engine

- **Relational & Spatial Metadata (`Postgres 16 + pgvector + PostGIS`):** Projects, entities, relationships, security markings, permissions, branch pointers, approvals, audit logs, vector embeddings, and geospatial geometries live in Postgres with Alembic migrations under `backend/migrations/`.
- **Canonical Tabular Storage (`Parquet` + `DuckDB`):** DataTables store immutable transactional Parquet snapshots (`DataTable.live_transaction_id`) queried analytically via DuckDB without locking OLTP tables.
- **Background Execution (`Redis` + `Dramatiq`):** Ingestion, OCR, entity resolution, pipeline DAG runs, and agent tasks execute asynchronously via `backend/worker_supervisor.py` and `backend/workers/scheduler.py`. Redis runs with `appendonly yes` and `maxmemory-policy noeviction` so accepted work is never silently evicted.
- **Standalone Primitives (`oss/`):**
  - `lodge-egress` guards every outbound HTTP call (connectors, webhooks, agents) against SSRF, DNS rebinding, redirect credential leaks, and unbounded bodies.
  - `lodge-verbatim` verifies that LLM-cited quotes exist verbatim in source documents and returns exact `[start, end)` character offsets.
  - `lodge-linkage` performs probabilistic record linkage with an explicit undecided band routed to human review.

---

## 5. Governance, Isolation & Branching

Every read and write—whether initiated by a human in the UI, an API client, an operational app, or an AI agent via MCP—passes through the same authorization and provenance path:

1. **Tenant & Project Isolation:** Scoped via [`backend/core/auth/caller_tenant.py`](backend/core/auth/caller_tenant.py), project memberships, and database-level isolation rules.
2. **ABAC & Security Markings:** Entities, documents, and table rows carry markings and classifications evaluated consistently across search, graph traversal, agent tools, and published apps.
3. **Copy-on-Write Project Branches:** Agents and operators can open an isolated project branch (`backend/modules/project_branches/`), stage ontology mutations or operational actions, inspect diffs and blast radius, require human approval, merge to `main`, and trigger external write-backs. Changes can be reverted on the branch before it merges. A merge is final; tables can be restored to an earlier version from their history.
4. **Provenance & Verbatim Audit Trail:** Extracted facts record their source document/table transaction and exact quote offsets; approvals and state mutations write to an append-only audit chain.

---

## 6. Sacred Contract Tests

Architectural invariants are enforced as executable tests under `backend/tests/contracts/`:

- **API surface inventory** (`backend/tests/contracts/architecture/test_api_surface_inventory_contract.py` + `api_surface_inventory.json`): Every FastAPI route must be registered with explicit authorization/tenant requirements, reviewed rationales, and AST-verified `proof_helpers`.
- **Open-core boundary** (`test_open_core_boundary_contract.py`): Guarantees core stays decoupled from `backend/enterprise/`.
- **Access & branch gates** (`test_access_boundary_gate_contract.py`, `test_branch_sacred_gate_contract.py`): Guard against privilege escalation and branch isolation regressions.
- **Mutation gate** (`oss/lodge-mutation-gate/`): Verifies that newly added security guards fail tests when mutated or deleted.

---

## 7. Deployment Topologies

| Topology | Compose File | Services | Intended Use |
|---|---|---|---|
| **Open-Core Quickstart** | [`docker-compose.core.yml`](docker-compose.core.yml) | `db`, `redis`, `migrate`, `api`, `worker`, `scheduler`, `realtime`, `sandbox-runner` | Single-machine self-hosting, local evaluation, CI/agent sandboxes |
| **Full Production Stack** | [`docker-compose.yml`](docker-compose.yml) | Multi-replica `api`, `nginx`, `sandbox-runner`, `app-ide`, `realtime`, `opensearch`, `uno`, dedicated workers | Lodge's hosted deployments. It needs secrets, a runtime database role, and certificates set up first, so it is not a one-command install; see [the deployment guide](docs/operations/deploying.md#the-full-compose-file) |
