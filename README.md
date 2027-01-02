<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/lodge-wordmark-dark.svg" />
    <source media="(prefers-color-scheme: light)" srcset="docs/images/lodge-wordmark-light.svg" />
    <img alt="Lodge" src="docs/images/lodge-wordmark-dark.svg" width="280" />
  </picture>
</p>

<h3 align="center">AI for the whole company.</h3>

<p align="center">
  The open-source Palantir Foundry alternative. Business-level infrastructure that represents your company as real business objects, so your people and their AI agents can build and operate on it safely.
</p>

<p align="center">
  <a href="LICENSE"><img alt="License: Apache-2.0" src="https://img.shields.io/badge/license-Apache--2.0-2d2d2d?style=flat-square&labelColor=1d1d1c&color=81BAFF" /></a>
  <a href="https://lodgelabs.ai/signup.html"><img alt="Try Lodge Cloud" src="https://img.shields.io/badge/cloud-Try%20Lodge%20Free-2d2d2d?style=flat-square&labelColor=1d1d1c&color=81BAFF" /></a>
  <a href="ARCHITECTURE.md"><img alt="Architecture" src="https://img.shields.io/badge/docs-ARCHITECTURE.md-2d2d2d?style=flat-square&labelColor=1d1d1c" /></a>
  <a href="docker-compose.core.yml"><img alt="Self-Host: Core Compose" src="https://img.shields.io/badge/self--host-docker--compose.core.yml-2d2d2d?style=flat-square&labelColor=1d1d1c" /></a>
  <a href="https://lodgelabs.ai"><img alt="Website" src="https://img.shields.io/badge/web-lodgelabs.ai-2d2d2d?style=flat-square&labelColor=1d1d1c" /></a>
  <a href="https://www.tensorblock.co/mcp/servers/github-lodge-data-lodge-7ef688ce"><img src="https://mcp-index.tensorblock.co/v1/servers/github-lodge-data-lodge-7ef688ce/badge.svg" alt="Indexed on TensorBlock MCP Index" /></a>
</p>

---

<p align="center">
  <a href="https://www.youtube.com/watch?v=wkYNk-_jgU0"><img src="docs/images/product-tour.webp" alt="Bring AI to the whole team. Watch the Lodge video." width="100%" /></a>
</p>

## Why Lodge exists

Each company has people and scarce resources which they use to provide value. Turning people and resources into value comes down to decisions. Most companies do a pretty good job of tracking their resources and people as data, so it should be pretty easy to simply feed this data to the best frontier AI to become a futuristic company, right?

Unfortunately, there are two walls that mean most companies can't even start.

**Understanding.** Imagine dumping all of a company's data into a centralized place so that AI agents can reason and build from all of that knowledge. No one (including the AI) has any idea what anything means. Business objects will be convoluted by systems that were never designed to talk to each other, causing conflicting, duplicated, and inaccurate data. Since data depend on each other, one error or quirk in one data point will propagate undetected, so you are left with a poisoned mess where you cannot trust anything.

**Access.** The second wall is even more concrete: you have no idea how to decide who is allowed to see what. How can a manager see [a summary that draws on a subset of the data](backend/modules/permissions/data_access/aggregate_privacy.py), but none of the individual sensitive employee data?

### Model the business first class

The way to start is to model the resources and people from the data first class: [identify each real supplier, order, machine and person](backend/modules/ontology/identity_resolution/) across all of the source systems, and represent how they link to each other. That's the ontology.

Almost no one who's heard of an ontology gets it. They think: oooh, we can make some fancy knowledge graph that connects concepts and knowledge, maybe get a .00001x increase in RAG efficiency, and show some cool graphs. It is not even remotely about that.

No two businesses run the same way, so rigid software and standard data models never quite fit. In Lodge you define your own: [what your objects are](backend/modules/ontology/entity_types/), [how they link](backend/modules/ontology/relationship_types/), and [what people can do with them](backend/modules/ontology/operations/). Once you have that, arbitrary data can come together from silos, and three things follow:

- **It's safe.** Business objects are not just random data. You can decide [who sees each object](backend/modules/permissions/data_access/evaluation.py), and even [each field on it](backend/migrations/sql/0959_field_scoped_mirror_reads.sql), so the right data gets to the right people and [their AI agents](backend/api/mcp/). You can track [where all the information came from](backend/modules/lineage/trace/traversal.py), [how it changes over time](docs/api/entity-timeseries.md), and [what decisions it concerns](docs/architecture-center/provenance-and-audit.md). [Governed actions](backend/modules/ontology/operations/approver_policy.py) keep [writeback to your other systems](backend/modules/ontology/operations/connector_write.py) bounded and safe.
- **It's flexible.** Business objects can be [integrated from many sources](backend/core/connectors/providers/), referenced in many different ways, and used across different concepts, with the same permissions.
- **People can think in terms of what they already know.** A non-data person can say, "hey yeah, let me [open this supplier's profile](backend/modules/ontology/entity_profiles/)," and get the complete picture without having to piece it together from all over the place.

### Why now

There is already widespread infrastructure for developers, such as databases and hosting. You can see how valuable AI makes it, because it is what AI uses to configure solutions. Lodge is that, but on the enterprise and operational side.

Before, it was insanely labor-intensive to map these ontologies, build solutions on them, and maintain them. AI finally makes it feasible at scale, and it's getting easier on an exponential curve.

### Why it's open source

We are here to bring this infrastructure to open source and to the rest of the market. We believe every business should have access to it, so that they can operate with AI with the maximum velocity and widest reach, safely.

The platform is also abstract and very hard to demonstrate. For all anyone knows, it is slop. Open-sourcing allows everyone to see that it truly has engineering depth, and to [try it out locally](#start-the-core-infra-stack) to get acquainted.

And the cost of software (time and money) is exponentially decreasing, so keeping the code proprietary is no moat. "High level" apps will be commoditized. Infrastructure will compound, since it is what AI configures to build those apps.

<table>
  <tr>
    <td width="50%">
      <img src="docs/images/app-builder.webp" alt="Lodge App Builder: build live operational apps alongside AI on top of governed records" width="100%" />
      <sub><strong>Build apps alongside AI.</strong> Every app runs directly on your governed records, permissions, and audit trail.</sub>
    </td>
    <td width="50%">
      <img src="docs/images/access-control.webp" alt="Lodge Access Control: preview who sees what and view as any person before shipping a rule" width="100%" />
      <sub><strong>Check who sees what first.</strong> Preview exact record-level access impact and view as any person before approving a change.</sub>
    </td>
  </tr>
  <tr>
    <td width="50%">
      <img src="docs/images/ontology-network.webp" alt="Lodge Ontology Network: explore how suppliers, plants, shipments, and exceptions connect" width="100%" />
      <sub><strong>See how everything connects.</strong> One live model of facilities, suppliers, orders, people, and relationships.</sub>
    </td>
    <td width="50%">
      <img src="docs/images/record-details.webp" alt="Lodge Record Details: inspect every fact, relationship, timeline, and source citation on an entity" width="100%" />
      <sub><strong>Trace every fact to its source.</strong> Inspect the exact source table, document citation, and value history on every record.</sub>
    </td>
  </tr>
</table>

---

## Quick Start: Self-Host the Core Stack

Prefer managed hosting? Start free on **[Lodge Cloud](https://lodgelabs.ai/signup.html)**.

To self-host you need Docker with at least **8 GB RAM** allocated. The core stack runs Postgres, Redis, the API with its MCP server and web UI, a background worker, the scheduler, the realtime editing service, and the Python sandbox runner. That covers the ontology, identity resolution, connectors, Python and SQL transforms, copy-on-write branches, actions, access control, and agents. It does not include in-browser Office editing, the app code editor, or OpenSearch.

### Start the Core Infra stack

```bash
git clone https://github.com/lodge-data/lodge.git
cd lodge
docker compose -f docker-compose.core.yml up -d
```

This pulls prebuilt Community images (`amd64` and `arm64`) from GHCR. Expect about 2 minutes on first boot, after the download, while the database is set up. Building from source with `--build` takes several minutes more. Wait until the API reports ready:

```bash
curl -fsS http://127.0.0.1:8000/healthz/ready
```

If something else already uses port 8000, set `LODGE_PORT`, for example `LODGE_PORT=8080 docker compose -f docker-compose.core.yml up -d`, and use that port in the URLs below.

Then print your one-time setup link and open it to create your admin account:

```bash
docker compose -f docker-compose.core.yml logs api | grep "First-run setup"
```

Only someone who can read that log can claim a new install, and `/setup` locks permanently once the first account exists. To try Lodge with realistic supply-chain data immediately, upload the 4 CSVs in [`docs-site/static/downloads/logistics-control-tutorial/`](docs-site/static/downloads/logistics-control-tutorial/) from **Library -> New -> Upload files**.

The built-in chat and agents need a model. Open **Admin -> AI** and add an API key from OpenAI, Google AI Studio, OpenRouter, MiniMax, or Azure OpenAI. Uploading data, the ontology, transforms, branches, and the MCP server work without one, so you can also [connect Claude Code, Codex, or Cursor](#connect-claude-code-codex-or-cursor-mcp) instead.

For headless or automated deployments (CI, containers, or coding agents), pass `LODGE_INITIAL_ADMIN_EMAIL` and `LODGE_INITIAL_ADMIN_PASSWORD` (at least 8 characters) in `.env` or your environment before starting Compose:

```bash
LODGE_INITIAL_ADMIN_EMAIL=you@company.com \
LODGE_INITIAL_ADMIN_PASSWORD='change-me-strong-password' \
docker compose -f docker-compose.core.yml up -d
```

> **Before other people use it:** Lodge generates its own `LODGE_SECRET_KEY` on first boot. Back it up with the database, because it encrypts your stored credentials: `docker compose -f docker-compose.core.yml exec api cat /var/lib/lodge-secrets/secret_key`. Set your own `POSTGRES_PASSWORD` and `LODGE_APP_DB_PASSWORD` in `.env` **before the first boot**. Postgres applies its password only when it creates the data volume, so changing `POSTGRES_PASSWORD` in `.env` later stops the stack from starting. Put a TLS proxy in front and set `LODGE_COOKIE_SECURE=true`. Set `LODGE_FRONTEND_URL` to the address people will open, so the links Lodge gives out work for them. The [deployment guide](docs/operations/deploying.md) covers this step by step.

---

## Connect Claude Code, Codex, or Cursor (MCP)

Every Lodge instance exposes a permission-aware Streamable HTTP MCP server at `/api/mcp`. Create an API key in **Admin -> API Keys**, or let a project's **Setup** screen issue one for that project. Then connect Claude Code:

```bash
claude mcp add --transport http lodge http://127.0.0.1:8000/api/mcp \
  --header "Authorization: Bearer <YOUR_API_KEY>"
```

Or paste this 1-prompt setup into Claude Code, Codex, or Cursor to spin up Lodge locally and run a full governed workflow:

```text
Clone https://github.com/lodge-data/lodge.git, start the Community Edition stack with
`LODGE_INITIAL_ADMIN_EMAIL=dev@example.com LODGE_INITIAL_ADMIN_PASSWORD='local-dev-password' docker compose -f docker-compose.core.yml up -d`,
and wait until `http://127.0.0.1:8000/healthz/ready` returns `{"status":"ready"}`.
Sign in via the API with those credentials, upload the 4 sample CSVs in
`docs-site/static/downloads/logistics-control-tutorial/`, create a new project branch,
stage an ontology entity change on that branch, inspect the branch diff, and
summarize the resulting URL and API endpoints I can explore next.
```

Files uploaded through the API without a folder land in **My files** of the account that uploaded them, so look there first if you do not see them in the project.

Lodge's MCP server is also [listed on Glama](https://glama.ai/mcp/servers/lodge-data/lodge), a directory of MCP servers.

---

## Architecture

<p align="center">
  <img src="docs/images/lodge-architecture.svg" alt="Lodge system architecture: ingestion, governed ontology and copy-on-write branches, permission-aware agents and operational apps, and approved write-back loop" width="100%" />
</p>

See **[`ARCHITECTURE.md`](ARCHITECTURE.md)** for the full monorepo map, backend layering rules, open-core hook architecture, and contract tests.

---

## What Lodge Ships

| Capability | Details |
|---|---|
| **First-Class Ontology & Identity Resolution** | Typed objects, links, temporal properties, canonical value normalization, multi-source reconciliation, duplicate review queues, and schema evolution |
| **Copy-on-Write Project Branches** | Isolate agent or analyst edits on a branch, diff mutations, check integrity and blast radius, require approval, and merge to `main`. Revert changes on the branch before you merge; a merge is final. Tables can also be restored from their history |
| **Operational Actions & Approvals** | Declared action types with approval queues, controlled write-backs to external systems, and tamper-evident audit logs |
| **Unified Access Control** | RBAC, record- and field-level ABAC rules, sealed security markings, Postgres RLS, "who sees what" diffs, and View-as impersonation |
| **Permission-Aware Agents & MCP** | Native MCP server and agent runtime that inherit the caller's exact roles, record rules, and markings |
| **Operational Apps & Workbenches** | Build and publish live apps, maps, GPU network graphs, automations, spreadsheets, and document workspaces on the same governed model |
| **End-to-End Traceability** | Trace every property and decision back through transforms, canonical Parquet/DuckDB tables, and exact source document spans |
| **60+ Connectors & Write-Back** | Native connectors for ERPs, CRMs, databases, files, and webhooks with connect-time SSRF protection |

---

## How Lodge Compares

| Capability | Lodge (Open Core) | Palantir Foundry / AIP | Read-only Ontology Layers | Ad-hoc Internal Apps / BI |
|---|---|---|---|---|
| **License & self-hosting** | Apache-2.0 core (`docker compose`) | Proprietary / enterprise contract | Open source or SaaS | Varies |
| **Formal operational ontology + entity resolution** | Included | Included | Graph / schema layer | Ad-hoc tables per app |
| **Copy-on-write project branches (diff, approve, merge)** | Included | Included | Not included | Not included |
| **Governed operational actions & source write-back** | Included (40+ write-back connectors + write-back proofs) | Included | Read-only | Custom glue per app |
| **Record- & field-level ABAC, markings, Postgres RLS & View-as** | Included | Included | Varies by tier | Re-built per app |
| **Operational apps + AI agents + MCP on one model** | Included | Included | Query / agent read only | Siloed |

---

## Open Core vs. Enterprise

Commercial code lives in one directory, [`backend/enterprise/`](backend/enterprise/); everything else is Apache-2.0. A CI test checks that core code never imports it directly, then blocks the import and confirms the application still loads with its core routes. The published Community Docker images do not contain the directory.

| Layer | License | Included |
|---|---|---|
| **Open Core (`LODGE_EDITION=community`)** | [Apache-2.0](LICENSE) | Ontology, identity resolution, Parquet/DuckDB tables, copy-on-write branches, operational actions and approvals, operational apps, connectors, agents, MCP server, traceability, local auth + Google/Microsoft OAuth + API keys + OAuth 2.1 MCP, **RBAC, ABAC, security markings, and Postgres RLS**. Also the rules that act on data (export-control, FERPA, IRB and consent checks, sensitive-data scanning), a person's data export and deletion, and Stripe billing; some of their admin screens need an Enterprise license to open |
| **Enterprise (`backend/enterprise/`)** | [Commercial](backend/enterprise/LICENSE) | OIDC and SAML sign-in, SCIM provisioning, tenant administration, custom domains and branding, usage quotas and dashboards, cost and billing reports, SOC 2 evidence and control reports, export-control, FERPA and IRB administration, audit-log delivery to a SIEM, fleet monitoring for managed deployments |
| **Standalone Libraries (`oss/`)** | Apache-2.0 | `lodge-verbatim`, `lodge-egress`, `lodge-linkage`, `lodge-mutation-gate` |

---

## Standalone Open-Source Libraries (`oss/`)

Several self-contained utilities extracted from Lodge live as standalone Apache-2.0 Python packages under `oss/` (installable from source directly from this repository):

| Package | What it solves |
|---|---|
| [`oss/lodge-verbatim`](oss/lodge-verbatim/) | Verify LLM quotes appear verbatim in source text and return exact `[start, end)` offsets across PDF/OCR noise |
| [`oss/lodge-egress`](oss/lodge-egress/) | SSRF-safe outbound HTTP for Python servers and agents (connect-time IP checks, per-hop redirect checks, DNS-rebinding protection) |
| [`oss/lodge-linkage`](oss/lodge-linkage/) | Lightweight deterministic and probabilistic record linkage library with an explicit `undecided` band for human review |
| [`oss/lodge-mutation-gate`](oss/lodge-mutation-gate/) | Diff-scoped mutation testing to prove newly added security guards are actually exercised by tests |

---

## Contributing, Security & Docs

- **Our thesis:** [You can't even start](https://lodgelabs.ai/blog/you-cant-even-start.html) and [Why companies that can build anything still buy the platform](https://lodgelabs.ai/blog/build-anything-still-buy-the-platform.html)
- **Architecture & codebase map:** [`ARCHITECTURE.md`](ARCHITECTURE.md)
- **Local development & PR workflow:** [`CONTRIBUTING.md`](CONTRIBUTING.md)
- **Security disclosures & patch policy:** [`SECURITY.md`](SECURITY.md)
- **Trademark policy:** [`TRADEMARK.md`](TRADEMARK.md)
- **Community standards:** [`CODE_OF_CONDUCT.md`](CODE_OF_CONDUCT.md)
- **Hosted documentation:** [docs.lodgelabs.ai](https://docs.lodgelabs.ai)
