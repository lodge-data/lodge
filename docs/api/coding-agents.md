# Drive Lodge from a coding agent

A coding agent can operate Lodge through the same public API as any other
customer integration. Lodge remains the system of record for authorization,
branch isolation, provenance, durable jobs, progress, cancellation, and audit.
The agent supplies planning and orchestration from the customer's own runtime.

No Lodge source checkout or Lodge-hosted chat agent is required. Lodge publishes
a reviewed OpenAPI contract containing only customer API routes. TypeScript
and Python clients are generated from that contract, so their methods and models
cannot drift from the deployed API. Agents that speak the Model Context Protocol
(Claude Code, Claude.ai, ChatGPT) can use the same contract as MCP tools; see
[Connect over MCP](#connect-over-mcp).

Start the agent with the [coding-agent operating prompt](coding-agent-prompt.md).
It explains Lodge's full data model and gives the agent a safe order of
operations from ontology design through resolution, governed actions, and the
finished App Workspace.

## Connect over MCP

Lodge serves a remote MCP server at `<LODGE_BASE_URL>/api/mcp` (Streamable
HTTP). Each operation of the public contract is one tool, named by its
`operationId` (for example `list_my_projects`, `upload_file_asset`,
`create_resolution_run`). A tool call runs the same route as the REST call,
with the same scopes, project allowlist, branch rules, rate limits and audit;
MCP adds no authority of its own. The tool list shows only the tools the
credential's scopes allow.

Arguments follow the OpenAPI operation: path and query parameters are
top-level arguments under their API names, the request body is `body`, and
`lodge_branch_id` works on a branch instead of Main (it is sent as
`X-Lodge-Branch-Id`). File uploads take `{"filename", "content_base64",
"content_type"}` objects. Binary downloads come back as base64 resources.

Call the `get_lodge_instructions` tool before making changes. It returns the
[coding-agent operating prompt](coding-agent-prompt.md), and works in chat
clients such as Claude.ai and ChatGPT, which can call tools but cannot open
prompts or resources.

Read it before advising how Lodge works as well. The default includes current
roles, My files and publication guidance from the canonical product docs. Pass
`topic` for a focused reference: `platform`, `ui`, `access`, `library`, `apps`,
`operating`, `branches`, `resolution`, `models`, `pipelines`, `connectors`,
`ontology` or `sources`. Topic responses also explain the reviewed exclusions: controls that
exist in Lodge but deliberately stay outside the external automation contract.

`platform` describes the Lodge interface and the features it already provides,
such as the project chat beside every app, Members, Connections, Branches and
approvals, with the rules for using them instead of rebuilding them. The
default response includes it. `ui` is the complete page map, administration
included, so an agent can tell a person exactly where to click. Both come from
the same registry as Lodge's own agent, and CI fails when that registry stops
matching the routes and navigation Lodge renders.
Tool descriptions name their instruction topic. A missing tool can reflect an
excluded control or an unapproved credential scope; it is not proof that the
product lacks the capability.

Every public method and reviewed exclusion declares its instruction topic in
`backend/api/public_api_manifest.json`. The instruction check validates those
links, reads complete canonical document sections and detects changes to the
topic's reviewed source files. Review the changed behavior and update its docs,
then run `python3 scripts/check-agent-instructions.py --record <topic> --reason
'<what was verified>'`. If the existing text remains correct, the reason must
explain that decision. Recording never substitutes for reviewing the behavior.
`python3 scripts/check-agent-instructions.py` is part of the SDK sync gate.
It detects unreviewed source changes; it cannot prove that a human's recorded
review is semantically correct.

The server also offers the `lodge_operating_instructions` prompt (the
[coding-agent operating prompt](coding-agent-prompt.md), also readable as the
resource `lodge://docs/coding-agent-prompt`). With `read:input_requests`, the
`lodge_project_setup` prompt and the `lodge://projects/{project_id}/setup`
resource return the project's setup goal and remaining steps (the same state as
the `get_project_setup` tool). When the agent needs a decision from a person, it
calls `create_input_request`; the person answers the card in Lodge, and the
agent reads the answer with `get_input_request`. Cards created over MCP are
recorded as requested through MCP.

### Machine sources, video, and models

Live machine data is a `machine_telemetry` connector. With `write:connectors`, an
agent creates it with `create_connector` (the default stream mapping comes from
`default_mapping`), which also creates its live pipeline: the connector step, a Map
into ontology step and a stream trigger. `issue_machine_telemetry_token` returns
the gateway token once; `get_machine_telemetry_endpoint` and
`list_machine_telemetry_rejections` (`read:connectors`) report receiving health and
turned-away messages. To transform a stream, `create_transform` (kind
`sql`) and add a `transform_run` step for it with `update_pipeline_definition`;
the live pipeline picks up the edit at its next window. Map derived columns with
a mapping that copies the stream mapping's `identity_resolution`, so they land on
the stream's entities. See [Machine telemetry](../machine-telemetry-intake.md). HTTP gateways
post with the connector's gateway token, not the agent's key. MQTT publishers use
broker credentials; the Lodge worker holds the subscription.

`read:documents` exposes project video discovery. `read:models` exposes model
configuration, versions, runs, runtime choices, and project compute availability.
For model history, page runs with `limit` and `offset`; use `limit` to request
the newest versions. Available-only listings report withheld and pending entries
in their response headers.
Batch prediction on a project branch may use its inherited Main model with an
approved version and branch-owned or unchanged inherited table snapshots; the
run and its tracking belong to that branch. Training and evaluation require a
model owned by the selected branch.
`write:models` permits model configuration, candidate-bundle registration, and
starting or cancelling runs. Registering a bundle from a file (`register_version_from_file`),
starting a draft from a version, and building a draft into a version answer `202` with a
model bundle job instead of the finished result, because a bundle can be up to 4 GiB.
Poll `get_model_bundle_job` (`GET /api/models/{model_id}/bundle-jobs/{job_id}`,
`read:models`) until its status is
`succeeded` (its `model_version` or `source_revision` is the result), `failed` (its `error`
carries the refusal `code`, `message` and the HTTP `status` the request would have
answered) or `cancelled`. `cancel_model_bundle_job`
(`POST /api/models/{model_id}/bundle-jobs/{job_id}/cancel`, `read:models` and
`write:models`) stops a job before it records anything. Only the caller who started a
job can read or cancel it. These scopes still require the caller's project and
model capabilities and do not grant access to runner administration, candidate
approval, or model release. A model whose sharing names its editors refuses
configuration, training, release and deployment from everyone else with a 404,
while inference stays available; a pipeline whose editors exclude the caller
likewise refuses edits but still runs. A person approves candidate code in Lodge before a
runner can execute it. See [Models](../capabilities/models.md).

Discover shared extraction and resolution models with
`GET /api/projects/{project_id}/model-publications` (`read:models`). Inspect each
publication's role, certification eligibility, availability, unavailable reason
and permitted serving profiles. Discovery does not create a model or grant
compute. Operator-approved M1 and M3 publications can be available without a
certification; their certification eligibility remains false.

Bind an available publication explicitly with
`POST /api/projects/{project_id}/model-publications/{publication_id}/bindings`
(`write:models`), selecting a returned `serving_profile_id`. The caller must also
hold the project's `model.write` and `model.release` capabilities. This creates
project- and branch-owned Model Asset, version, release and deployment pins;
inference inputs, outputs, audit and spending remain in the consumer project.
Existing project policy, deployment entitlement, regions, profiles and spending
limits still apply. Binding does not provision those permissions or budgets.
`make_default_encoder` defaults to false. Set it only for an explicitly chosen
first M2 encoder; an existing default cannot be replaced by binding. M3 is a
resolution scorer and cannot be the default encoder. Select its returned local
Model Asset through the ordinary ready resolution options and contract pins.
M1 is an entity extractor. M1 and M3 use compatible tenant-provisioned compute;
an organization administrator can enable their profiles in Model Compute without
replacing existing budgets or project restrictions.

Platform publication is a system publisher control outside this MCP connection.
A system administrator can publish M1 and M3 directly; other roles retain their
qualification requirements. Do not recreate a model privately, use custom
endpoints or switch to unapproved LLM spending to bypass an unavailable publication.

Existing connections do not acquire additional scopes when tools are added.
Reconnect and review the permissions to enable model work, or have the key owner
update its explicit grants.

### Claude Code with a project key

Issue a key as in [step 1](#1-issue-a-project-key), then:

```bash
claude mcp add --transport http lodge "$LODGE_BASE_URL/api/mcp" \
  --header "Authorization: Bearer $LODGE_API_KEY"
```

### Local App & Type-Safe Workflow (`@lodge-labs/cli`)

When building or iterating on a multi-file App Workspace or an external
`@lodge-labs/sdk` frontend from a local coding agent (Claude Code, Codex,
Cursor), use `@lodge-labs/cli` alongside MCP so edits happen on local files
with TypeScript checking, hot reload, and mechanical pre-push guardrails:

```bash
npx @lodge-labs/cli login --url "$LODGE_BASE_URL" --api-key "$LODGE_API_KEY"
npx @lodge-labs/cli branch create my-feature --project "$LODGE_PROJECT_ID"
npx @lodge-labs/cli app pull "My App" --project "$LODGE_PROJECT_ID"
npx @lodge-labs/cli types
npx @lodge-labs/cli app check
npx @lodge-labs/cli app push --verify-build
npx @lodge-labs/cli branch diff

# Local Python ontology functions
npx @lodge-labs/cli fn pull --project "$LODGE_PROJECT_ID"
npx @lodge-labs/cli fn test functions/my_function.py
npx @lodge-labs/cli fn push functions/my_function.py --test
```

`lodge app pull` and `lodge init` fetch Lodge's live canonical guidance from
`GET /api/agent-instructions` (the same registry that backs MCP
`get_lodge_instructions`), write `.lodge/AGENT_GUIDE.md`, and link it from
`AGENTS.md` and `CLAUDE.md` so coding agents follow Lodge best practices
automatically. `lodge app check` blocks API-key leaks, unpinned npm ranges,
Node-only imports, and accidental pushes directly to `Main`, and warns on heavy
custom CSS or hand-maintained `model.ts` files without `lodge.generated.ts`.
`lodge fn pull` writes Python functions into `functions/*.py` alongside
`functions/lodge_types.py`, `lodge fn check` validates Python syntax and
Lodge's transform-only import policy locally, and `lodge fn test` runs Lodge's
remote `dry-run` (automatically switching to `dry-run-jobs` for package-backed
functions) against unsaved local code before `lodge fn push`.
`lodge branch diff` flags generic `Ontology Operation` branch entries, unstaged
changes, and new operations with zero verified runs before merge.

### Sign in with OAuth (Claude Code, Claude.ai, ChatGPT)

Add the server without a key:

```bash
claude mcp add --transport http lodge "$LODGE_BASE_URL/api/mcp"
```

then run `/mcp` in Claude Code and choose **Authenticate**. In Claude.ai, add a
custom connector with the URL `<LODGE_BASE_URL>/api/mcp`.

In Cursor, add the server to `~/.cursor/mcp.json` (or the project's
`.cursor/mcp.json`) as `{"mcpServers": {"lodge": {"url": "<LODGE_BASE_URL>/api/mcp"}}}`
and choose **Connect** in Cursor's MCP settings. Cursor signs in through the
same approval screen.

In ChatGPT, open **Plugins**, choose **Add → Add custom MCP server**, enter a
name and the server URL `<LODGE_BASE_URL>/api/mcp`, and select **OAuth**.
Review the connection warning, create the plugin, and install it. Start a new
chat and select the Lodge plugin before asking it to build. Refresh the
plugin's tool metadata after changing the server's public tool contract.
OpenAI documents the current flow in [Add custom MCP server](https://developers.openai.com/api/docs/guides/custom-mcp-server).

For a private deployment, OpenAI's [Secure MCP Tunnel](https://developers.openai.com/api/docs/guides/secure-mcp-tunnels)
keeps the MCP endpoint off the public internet. The tunnel must be available to
the intended ChatGPT workspace, and its client must remain running. The tunnel
carries MCP traffic; it does not automatically make a private OAuth authorization
server reachable. Verify both paths before recording a setup walkthrough.

The client registers itself and opens Lodge in the browser. A person without a
Lodge account sees **Create an account** on the sign-in page when the
deployment offers self-serve signup; it opens signup with the deployment's
starting use case for AI-app signups already chosen
(`LODGE_SELF_SERVE_AGENT_SIGNUP_USE_CASE`, a key of the configured use-case
templates). Once the account is ready, connect again from the AI app. Sign in, select the
project you intend to build in, review the permissions (uncheck any you do not
want to grant), and choose **Approve**. Confirm the selected project rather than
accepting the default project in the consent screen.
The screen says that Lodge will act as you, with your permissions, across
your projects in the organization it names. If you belong to several, that is the
one selected in Lodge: switch organizations there first to approve another. Each
connection covers one organization. To confine the app to one project
instead, open **Advanced**, select **Limit this connection to one project**,
and choose the project.

What the approval grants:

- An access token that is a Lodge API key named `MCP: <app name>`, acting as
  you, holding only the permissions you left checked. By default it has no
  project list: it reaches exactly the projects you can open in your
  organization, with your role in each. A one-project connection is confined
  to that project. The token expires after one hour and never exceeds what
  your own account can do.
- A refresh token, valid for 30 days of inactivity, that the app exchanges for
  a new access token. Every refresh issues a new refresh token. Presenting an
  old one again revokes the connection, since it means the token was copied.
- `merge:branches` and `write:projects` are offered and checked like every
  other permission. They only narrow your role, never widen it: the app can
  merge a branch into Main only in projects where your role may merge, and can
  create a project only if your role may create projects.
- A connection keeps the permissions it was approved with; a refresh never
  adds one. A connection approved before `merge:branches` was offered (or with
  it unchecked) has no `merge_branch` tool, and the server's instructions tell
  the agent which permissions are missing. Reconnect the app and approve again
  to add them.
- A system administrator, who belongs to no organization, limits the
  connection to one project. Inside that project the connection acts with the
  administrator's authority (it can merge there); it reaches no other project
  and no administration surface.

Because the connection usually covers several projects, the agent confirms
which project to work in before it changes anything: it lists your projects
with `list_my_projects` and asks you, or creates a new project with
`create_project` when you ask for one.

To disconnect, remove the connector in the app (it revokes the tokens), or
revoke the `MCP: <app name>` key under **Admin → API Keys**. The app can no
longer refresh after that. A connection also stops refreshing when your
account is deactivated, you leave the organization, the organization is
suspended, or, for a one-project connection, you lose access to the project.

Discovery follows the MCP authorization specification:
`/.well-known/oauth-protected-resource/api/mcp` names Lodge as the
authorization server, and `/.well-known/oauth-authorization-server` lists the
registration, authorization, token and revocation endpoints. PKCE (S256) is
required, redirect URIs must match a registered URI exactly (a loopback http
URI matches on any port, as RFC 8252 requires for CLI clients), and only https,
loopback http, and reverse-DNS app schemes can be registered.

Every tool carries `readOnlyHint`, `destructiveHint`, `idempotentHint` and
`openWorldHint`, so clients can ask before changing anything. GET operations
are read-only and DELETE operations are destructive. Every POST, PUT and PATCH
declares its effect as `mcp_effect` in `backend/api/public_api_manifest.json`:
`read` (changes nothing, such as a batch lookup), `additive` (only adds a
record, version, draft or job) or `destructive` (changes, replaces, removes,
merges, cancels, changes an audience, or runs work that rewrites data; being
reversible in Lodge does not make it additive). `mcp_open_world: true` marks
operations that reach an external system through a connector or the public
internet through a published app. The tool list refuses to build when a write
operation has no declared effect. Each tool also declares `securitySchemes`
(OAuth 2, with the scopes it needs) for clients such as ChatGPT.

AI-agent directories confirm domain ownership from three public documents,
each served only when its value is configured:
`/.well-known/mcp-registry-auth` (`LODGE_MCP_REGISTRY_AUTH_PROOF`, the official
MCP registry's HTTP namespace record), `/.well-known/openai-apps-challenge`
(`LODGE_OPENAI_APPS_CHALLENGE`) and `/.well-known/glama.json`
(`LODGE_GLAMA_CLAIM`). An unset value answers 404.

The server speaks the initialize-handshake MCP revisions (2025-11-25,
2025-06-18 and 2025-03-26) and answers each request with one JSON response.
Clients built for the 2026-07-28 revision fall back to the handshake
automatically.

## 1. Issue a project key

In **Admin → API Keys**, choose **New key**, select one project, and use the
**Agent operator** preset. Review the checked scopes before issuing the key:
the preset can differ by deployment, and the key grants only the scopes shown
at issuance. In particular, confirm `write:branches` before expecting branch
creation, and `read:connectors`/`write:connectors` or
`read:pipelines`/`write:pipelines` before automating those features. A key
never gains a scope added to the preset after it was issued; issue a new key
to pick up new scopes.

The preset never includes `merge:branches`, the permission to merge a branch
into Main. It is off by default. Check it at issuance, or later with the
**Merge to Main** checkbox on the key's row, only when the agent should merge
its own branches (see [Version control](#version-control)). Only an
administrator signed in to Lodge can grant it; an API key cannot grant it to
itself or to another key.

Keep the default expiration and rate limit unless the integration has a known
longer lifecycle. The plaintext key is shown once. Store it in the customer's
secret manager, never in source control or a browser bundle.

```bash
export LODGE_BASE_URL=https://lodge.example.com
export LODGE_API_KEY=exk_...
export LODGE_PROJECT_ID=00000000-0000-4000-8000-000000000001
```

`LODGE_BRANCH_ID` is optional. Omit it to operate on Main. Send it as
`X-Lodge-Branch-Id` when working on a branch.

On a branch, an edit to a record that came from Main (an entity profile, a
relationship interval, a type, an operation type, a rule, a function, a mapping,
a workspace, a document re-upload) copies the record into the branch and edits
the copy. Main is unchanged until the branch merges. Keep using the id you read:
later edits on the same branch land on the same copy. Runs and resolution
decisions recorded on Main, and disabling a Main resolution contract, cannot be
changed from a branch: those requests answer `409` and say to switch to Main.

Create a branch through the public API before making a set of related changes:

```bash
curl -fsS -X POST "$LODGE_BASE_URL/api/admin/pipelines/branches" \
  -H "Authorization: Bearer $LODGE_API_KEY" \
  -H 'Content-Type: application/json' \
  -d "{\"project_id\":\"$LODGE_PROJECT_ID\",\"name\":\"agent-build-readiness\"}"
```

Set `LODGE_BRANCH_ID` to the response `id` before sending branch-aware writes.
This call requires `write:branches`, and the key must allow the target project.
The branch header applies to subsequent project-data and App Workspace writes;
do not send it on the branch-creation request.

## 2. Prove the credential boundary

```bash
curl -fsS "$LODGE_BASE_URL/api/auth/me" \
  -H "Authorization: Bearer $LODGE_API_KEY"
```

Check `granted_project_ids` and `granted_scopes` before allowing an unattended
agent to write. A project key returns `is_admin: false` even when its owner is a
system administrator; the project allowlist remains the stronger boundary.
`granted_project_ids: null` means the credential reaches every project its
owner can open in their organization, which is the default for an app
connected through OAuth. Such an agent must confirm the project before
writing.

### Create a project

With `write:projects`, `POST /api/projects` (`create_project`) creates a
project in the key owner's organization, owned by that person. It needs the
same role a person needs to create a project in Lodge, it counts toward the
organization's project limit, and it records `project.created` like a project
created in the app. A key confined to a project list can never create
projects.

```bash
curl -fsS -X POST "$LODGE_BASE_URL/api/projects" \
  -H "Authorization: Bearer $LODGE_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"name": "Line 4 rollout"}'
```

## 3. Install a typed client

```bash
npm install @lodge-labs/api-client

cat >lodge-python-sdk-config.yml <<'YAML'
project_name_override: lodge-api-client
package_name_override: lodge_api_client
YAML

uvx --from openapi-python-client==0.29.1 openapi-python-client generate \
  --url "$LODGE_BASE_URL/api/public-openapi.json" \
  --config lodge-python-sdk-config.yml \
  --output-path ./lodge-api-client

python -m pip install ./lodge-api-client
```

Neither needs Lodge source; see [SDKs](sdks.md#install-the-client) to generate
the TypeScript client yourself. The same contract
has an interactive reference at `/api/public-docs`. The full internal schema is
separate and is not an SDK input.

For TypeScript, configure the client once:

```ts
import { Configuration, ResolutionApi } from "@lodge-labs/api-client";

const configuration = new Configuration({
  basePath: process.env.LODGE_BASE_URL!,
  accessToken: process.env.LODGE_API_KEY!,
  headers: process.env.LODGE_BRANCH_ID
    ? { "X-Lodge-Branch-Id": process.env.LODGE_BRANCH_ID }
    : {},
});
const resolution = new ResolutionApi(configuration);
const projectId = process.env.LODGE_PROJECT_ID!;

const run = await resolution.createResolutionRun({
  entityResolutionRunCreate: {
    projectId,
    entityTypeName: "supplier",
    applyAutoMerge: false,
    runToConvergence: true,
  },
});

while (true) {
  const current = await resolution.getResolutionRun({
    runId: run.id,
  });
  console.log(current.status, current.progress);
  if (["completed", "failed", "cancelled"].includes(current.status)) break;
  await new Promise((resolve) => setTimeout(resolve, 2000));
}
```

A run moves through `pending`, `queued`, `running`, and `cancelling` to one of
`completed`, `failed`, or `cancelled`.

`applyAutoMerge` defaults to `true` in the contract: always send `false` for
the initial run, and review candidate and survivorship evidence before
considering automatic merges.

## 4. Set up governed data

The generated clients cover file upload, document reads, connectors, ontology
types, entities, relationships, time-series observations, tabular mappings,
functions, pipelines, governed operations, operational rules, spreadsheets,
App Workspaces, and resolution. Writes remain subject to the selected project's
role and policy checks. In Python, carry the branch header on the authenticated
client:

```python
from lodge_api_client import AuthenticatedClient

client = AuthenticatedClient(
    base_url=base_url,
    token=api_key,
    headers={"X-Lodge-Branch-Id": branch_id} if branch_id else {},
    raise_on_unexpected_status=True,
)
```

Upload original sources before deriving ontology records from them. The
generated Python client accepts a binary stream through its generated `File`
type. Do not set a `media_*` field for an ordinary PDF, CSV, spreadsheet,
Markdown file, or other non-media source; those fields opt the upload into
operational image or video validation.

```python
from pathlib import Path
from uuid import UUID

from lodge_api_client.api.data import (
    download_file_asset as download_file,
    upload_file_asset as upload_file,
)
from lodge_api_client.models import FileAssetRead, UploadFileAssetBody
from lodge_api_client.types import File

source = Path("incoming-standard.pdf")
with source.open("rb") as stream:
    asset = upload_file.sync(
        project_id=UUID(project_id),
        client=client,
        body=UploadFileAssetBody(
            file=File(
                payload=stream,
                file_name=source.name,
                mime_type="application/pdf",
            )
        ),
    )
if not isinstance(asset, FileAssetRead):
    raise RuntimeError(f"Upload failed: {asset!r}")

download = download_file.sync_detailed(
    project_id=UUID(project_id),
    file_id=asset.id,
    client=client,
)
assert download.content == source.read_bytes()
```

The generated TypeScript client uses a `Blob` for the same multipart field and
returns a `Blob` from the content endpoint:

```ts
import { readFile } from "node:fs/promises";
import { Configuration, DataApi } from "@lodge-labs/api-client";

const bytes = await readFile("incoming-standard.pdf");
const data = new DataApi(new Configuration({
  basePath: process.env.LODGE_BASE_URL!,
  accessToken: process.env.LODGE_API_KEY!,
}));
const asset = await data.uploadFileAsset({
  projectId,
  file: new Blob([bytes], { type: "application/pdf" }),
});
const downloaded = await data.downloadFileAsset({
  projectId,
  fileId: asset.id,
});
if (downloaded.size !== bytes.byteLength) throw new Error("Source byte count changed");
```

For operational images and video only, `media_source_class` is one of
`observed`, `imported`, `inferred`, or `simulated`; `media_role` is one of
`single`, `before`, `after`, or `preview`. Before/after media also requires a
collection ID. Persist the returned file asset ID on every derived record or
evidence locator that depends on the source.

## Load data in bulk

A repeated load on a project branch checks earlier completed loads visible on that branch.

Per-record writes (`create_entity`, `create_relationship`,
`insert_entity_timeseries_observations`) suit corrections and small sets. Load
anything larger as a table and project it into the ontology with a tabular
mapping: one upload and one materialization run replace thousands of requests,
and every entity, property, observation, and relationship keeps its source row
as provenance.

Video and other original files use the shared resumable `uploadFile` method.
Read the deployment's upload limit first; configured Azure whole-file scanning
supports up to 50 GB. Parts, quarantine and completed files remain in Blob.
Deployments preserve active safety and storage work. After a worker crash,
recovery retries retained staging without resending the upload and reuses a
completed quarantine object. A connection failure while a finished upload is
checked or stored queues another attempt on its own (at most three attempts,
within the upload's deadline). Meanwhile the session's `phase` reads
`Retrying after a connection problem`; keep polling it and do not send the
file again. See [large file uploads](file-uploads.md).

Label an asset with `create_tag` (`write:documents`). A label's color belongs
to the label: a tag added without `color` takes the color that label already
has in the project.

1. Upload a CSV, TSV, or Excel file with `upload_table` (`write:documents`).
   The response is `202` with a `job_id`; poll `get_ingestion_job` until
   `status` is `complete`, `failed`, or `cancelled`, then read the table ID from
   `result_details["datatable_id"]`. Uploading bytes identical to a live table
   returns `deduped: true` and `existing_table_id` instead of a job.
2. Inspect the table with `get_table` (columns and types) and `preview_table`
   (rows, up to 1,000 per page). `create_table_ontology_profile` returns column
   profiles and candidate identity keys. On a project branch, the table
   metadata resolves to the selected branch's version.
3. Create the mapping with `create_tabular_ontology_mapping`, then start
   `materialize_tabular_mapping` and poll `get_tabular_materialization_run`
   until `status` is `completed`, `completed_with_errors`, `failed`, or
   `cancelled`. On `completed_with_errors`, read `failures` and
   `failed_row_count`. On `failed`, the counts (`row_count`, `entity_count`,
   `relationship_count`) are what the run had already committed before it
   failed, so a failed run can still have written entities. `failed_row_count`
   counts only source rows that failed; a run-level failure is in `error` and
   `failures`. When the committed count could not be established, the agent
   run payload returns the counts as `null` with `counts_unavailable_reason`.
4. On the next refresh, upload with `replace_table_id` (the new file replaces
   every row, keeping the table's ID and history) or `append_to_table_id` (adds
   a chunk; re-sending an identical chunk is a no-op), then materialize the same
   mapping again. Rows are keyed by the mapping's `identity_columns`: existing
   entities update in place and entities whose rows disappeared are archived.
   Materializing an unchanged table is a no-op unless `force_rebuild` is set.
   When a new run writes a new table instead (a model upgrade), map that table
   with `replaces_mapping_id` set to the previous mapping: the same entities are
   updated, so their ids, reviews, history and links survive the upgrade.
   A table someone opened as a spreadsheet can still be replaced. That
   spreadsheet's next `materialize_spreadsheet_workspace` then returns 409
   until `reseed_spreadsheet_workspace` loads the new version into it, so an
   older copy of the rows never overwrites the new file.

When you built the table yourself from other sources (a plan drawing you
digitized, a public dataset you clipped, a register you compiled from
documents), name them with `record_table_derivation` (`POST
/api/tables/{table_id}/derived-from`, `write:documents`): each source is a
file, document or table in the project, a document optionally with its
1-based `page_number`, plus one `method` that says how the table was made.
Upload the original sources first. The lineage of every value mapped from the
table then reaches those sources, and `get_table_derivation` lists them.
Recording the same source again is a no-op. Record them on Main.

For a table backed by Google Sheets, `read_live_source_row` reads the current
source row by a unique column value. It requires complete table row and column
access and the source connection's read grant; a changed source schema or a
file outside the connection's selection is refused. Use the returned values
to check a pending row update. Sheets cannot atomically compare those values
and write, so a concurrent edit can still land between the check and write.

```python
import time
from pathlib import Path
from uuid import UUID

from lodge_api_client.api.data import get_ingestion_job, upload_table
from lodge_api_client.api.ontology import (
    create_tabular_ontology_mapping,
    get_tabular_materialization_run,
    materialize_tabular_mapping,
)
from lodge_api_client.models import MappingCreate, MaterializeBody, UploadTableBody
from lodge_api_client.types import File

source = Path("player_games.csv")
with source.open("rb") as stream:
    accepted = upload_table.sync(
        client=client,
        body=UploadTableBody(
            file=File(payload=stream, file_name=source.name, mime_type="text/csv"),
            project_id=UUID(project_id),
            display_name="Player games",
        ),
    )
if accepted.deduped:
    table_id = accepted.existing_table_id
else:
    while (job := get_ingestion_job.sync(job_id=accepted.job_id, client=client)).status not in (
        "complete", "failed", "cancelled",
    ):
        time.sleep(2)
    if job.status != "complete":
        raise RuntimeError(f"Upload {job.status}: {job.error_message}")
    table_id = job.result_details["datatable_id"]

mapping = create_tabular_ontology_mapping.sync(
    project_id=UUID(project_id),
    client=client,
    body=MappingCreate.from_dict({
        "datatable_id": str(table_id),
        "mapping_config": {
            "entity_type": "player",
            "display_name": "Player",
            "stratum": "world",
            "identity_columns": ["player_id"],
            "name_column": "player_name",
            "aggregation": "time_series",
            "property_mappings": [
                {"property": "position", "column": "position", "type": "string"},
            ],
            "time_series_properties": [{
                "property": "points",
                "timestamp_column": "game_date",
                "value_column": "points",
                "value_type": "number",
                "shadow": "mean",
            }],
        },
    }),
)
run = materialize_tabular_mapping.sync(
    mapping_id=mapping.id, client=client, body=MaterializeBody()
)
while run.status not in ("completed", "completed_with_errors", "failed", "cancelled"):
    time.sleep(5)
    run = get_tabular_materialization_run.sync(run_id=run.id, client=client)
print(run.status, run.entity_count, run.relationship_count, run.failed_row_count)
```

### Mapping configuration

`mapping_config` is validated when the mapping is created; a `422` names the
field that failed. Unknown top-level keys are ignored rather than rejected, so
check spelling against this list.

| Key | Meaning |
|---|---|
| `entity_type` | Required. Lowercase snake_case type name. Created through the approval path if it does not exist; `stratum` (`world` or `operational`) is then required. |
| `display_name` | Mapping name and, for a new type, its display name. |
| `identity_columns` | Required. Columns whose values identify one entity. They are the upsert key for every later materialization. |
| `name_column` / `name_template` | Display name source; a template uses bare column tokens such as `"{first} {last}"`. Without either, the identity values joined with ` / `. |
| `aggregation` | `row_per_entity` (default), `latest_per_identity` (needs `latest_recency_column`), `time_series`, or `aggregate_per_identity`. |
| `property_mappings` | Static properties: `{property, column, type, temporal?}`; `type` is `string` (default), `number`, `boolean`, `date`, `datetime`, `json`, `url`, `enum`, or `geometry`. Each cell is checked like an API write against the property's type on the entity type (else this `type`) and stored normalized (`"true"` becomes `true`); a cell the type refuses (`"Yes"` for a boolean) fails its row, and the run's `failures` name the property, column, and value. A `row_per_entity` mapping is refused at approval when rows with the same identity hold different values for a mapped column, because one value per record would keep only the last row: map that column in `time_series_properties`, use `latest_per_identity`, or set `"temporal": false` on its property mapping when one value per record is right. |
| `time_series_properties` | Required with `aggregation: "time_series"`: `{property, timestamp_column, value_column, value_type, shadow}`. `value_type` is `number`, `string`, `boolean`, or `datetime`; `shadow` (the current value shown on the entity) is `latest` (default), `first`, `mean`, `sum`, `min`, `max`, or `count`. |
| `relationship_mappings` | Relationships from this mapping's entity to another mapping's entity, or to records found by identifier claim (see below). |
| `row_filter` | `{column: value}`; only matching rows feed this mapping. |
| `allow_blank_identity_values` | Default `false`: rows with a blank identity are skipped. |
| `identity_resolution` | Optional. Identifier claims and identity keys this source declares (see Identifier claims below). Unlike top-level keys, an unknown key here or in a claim entry is rejected with a `422`. |
| `replaces_mapping_id` | The mapping this one takes over from another table, such as a model's previous output table. Requires the same `entity_type`, `identity_columns` (with the same column types) and `row_filter`. Approval supersedes that mapping; materializing this one updates its entities in place by identity, archives the ones whose rows are gone, and moves their provenance to this table. Relationships that target the old table or mapping follow to this one. |

#### Editing mapped values

On Main, edits to mapped properties can update the originating connector.
For a transform, confirm the synced column and any reverse value mapping in
**Source write-back** before editing. Review unresolved writes there and retry
after fixing the connection. A retry uses the record's current value.
See [Source write-back](../source-writeback.md) for the supported connectors
and conflict policies.

#### Identifier claims

An identifier claim records a real-world key on each entity a mapping writes,
such as a customer number, so other mappings can link to the entity by that
key. Declare claims in `identity_resolution.identifier_claims`:

```json
{
  "entity_type": "customer",
  "identity_columns": ["custid"],
  "name_column": "name",
  "property_mappings": [
    {"property": "customer_number", "column": "custnum", "type": "string"}
  ],
  "identity_resolution": {
    "identifier_claims": [
      {"namespace": "customer_number", "column": "custnum", "role": "entity_unique"}
    ]
  }
}
```

| Claim key | Meaning |
|---|---|
| `namespace` | Required. The identifier's namespace. A registered name, or the `property` that `column` maps to in `property_mappings`: Lodge registers that name when the mapping is approved. |
| `column` | Required (alias `source_column`). An identity column or a column mapped in `property_mappings`. |
| `role` | `entity_unique`: one value names exactly one record. Use it for any key other mappings link through. `weak_signal`: a hint for review only. `composite_component` (the default): a part of a composite key, which identifies nothing by itself. |
| `confidence` | `0` to `1`, default `1`. |
| `conflict_scope` | Where two records holding the same value count as a conflict. |
| `use_as_composite_component` | `false` keeps the claim out of composite keys built from its column. |

Claims add keys. The mapping keeps the identity its `identity_columns`
produce unless `identity_resolution` sets `composite_keys`,
`composite_from_identity_columns: false`, or a `strategy`. Other
`identity_resolution` keys: `composite_keys`, `composite_from_identity_columns`,
`default_scope` (`source_asset` or `project`), `strategy`, `activation_gates`,
and `enabled`. No resolution contract is needed first.

When a row's `entity_unique` value names a record another writer made, the row
attaches to it instead of creating a record. It adds the properties the
record's owning mapping does not map, each cited to its row. A blank cell
clears a value the record holds but never adds an empty field to it.

To link another table through the claim, give its relationship entry
`target_identifier_namespace` (see below). Orders that carry `custnum` reach
the customer holding that `customer_number` claim:

```json
{
  "relationship_type": "ordered_by",
  "source_columns": ["custnum"],
  "target_entity_type": "customer",
  "target_identifier_namespace": "customer_number"
}
```

Approve and materialize the customer mapping first. The link resolves against
claims that already exist, and a run reports values no record holds as
unresolved.


this table holding the target's key), and either `target_mapping_id` (a
mapping whose `identity_columns` equal `target_identity_columns`) or
`target_datatable_id`. `target_mapping_id` names the target's lineage, not one
version: it resolves to whichever mapping now holds those entities, through new
versions on the same table, a retired mapping re-mapped on its table with the
same `entity_type` and `row_filter`, and `replaces_mapping_id`. After replacing
a target mapping, leave the mappings that link to it as they are; they keep
working without being edited or re-approved, including mappings that link to
each other. A reference fails only when no active mapping carries the lineage. Set `target_entity_type` so a missing relationship type
can be created. Edges always run from this mapping's entity to the target.
`valid_from_column` and `valid_to_column` accept ISO dates, datetimes, or
four-digit years:

```json
{
  "relationship_type": "plays_for",
  "source_columns": ["team_id"],
  "target_mapping_id": "<the teams mapping id>",
  "target_identity_columns": ["team_id"],
  "target_entity_type": "team",
  "valid_from_column": "start_date",
  "valid_to_column": "end_date"
}
```

To link to a target mapping in another project of the same organization, set
`target_project_id` to the owner's project ID and declare that project on the
target side of the relationship type. The writer needs read access to the
owner project. Targets resolve on the owner's Main; a missing target remains
unresolved and does not create a placeholder in that project. Aggregated and
join-table mappings can use foreign targets as well.

Every run checks that access again for the person who approved the mapping
version and, when a person started the run, for that person too. If either can
no longer read the owner's ontology data, the relationship matches nothing and
its rows count as unresolved with the reason `target project not readable`. A
target the owner restricted matches only when both may read it now. The run
reports unresolved targets of another project by count and reason only, never
by the values the rows named.

When the targets already exist but no single mapping's rows name them, link
by identifier instead. A roster table that names teams by an analytics team ID
reaches every team holding that ID as an identifier claim, whichever mapping or
source wrote the claim. Set `target_identifier_namespace` to the registered
namespace name exactly as registered, `target_entity_type` to the type the
relationship type links to, and exactly one column in `source_columns` holding
the value:

```json
{
  "relationship_type": "played_for",
  "source_columns": ["teamid"],
  "target_entity_type": "team",
  "target_identifier_namespace": "court_metrics_team_id"
}
```

The namespace must be declared unique for that type in the project that owns
the targets: `entity_unique` in the type's resolution contract, or in the
`identity_resolution.identifier_claims` of an active mapping of that type.
Such an entry takes no `target_mapping_id`, `target_datatable_id`,
`target_identity_columns`, join-table keys, or `unresolved_target_policy`.
Each value links to the one live (not archived) record of the type holding a
valid claim with that value, after merges. A value no live record holds, or
one that several hold, stays unresolved and the run's unresolved samples say
which, and a run never creates a target. Values are normalized the same way
identifier claims are. `target_project_id` works as for target mappings, with
the same access checks, restricted-record filtering and value-free reporting.
To link records to others this same mapping creates, use `target_mapping_id`
naming the mapping instead. Entries resolved by identifier always run on the
row-at-a-time materialization path, and bounded recovery replays refuse them.

A source row can be required to name a known record. Set
`"row_requires_target": true` on one or more identifier entries, and a row
becomes a record only when at least one of them links it to a target. A row
none of them resolves writes no record, and a record an earlier run wrote for
that row is retired as stale. A table of calls and emails mapped to
touchpoints this way yields touchpoints only for the calls and emails whose
email address or phone number a person record claims, with no name matching.
The flag applies only to identifier entries and only to `row_per_entity`
mappings. A skipped row is evaluated again each time a run materializes it, so
it becomes a record once some record claims its value.

When the column holds record ids instead of the identifier, such as a staff
table whose `team_entity_id` names a team record of this project and only that
record carries the analytics team ID as a claim, add
`source_record_entity_type` (the type of the named records) and, for records
of another project of the organization, `source_record_project_id`:

```json
{
  "relationship_type": "staff_listing_for_team",
  "source_columns": ["team_entity_id"],
  "target_entity_type": "basketball_team",
  "target_identifier_namespace": "court_metrics_team_id",
  "target_project_id": "<project that owns the teams>",
  "source_record_entity_type": "team"
}
```

Each cell is read as the id of a record of that type. The run takes the valid
claim that record holds in `target_identifier_namespace` (its survivor's too,
when it was merged; an archived record still names its value) and links to the
one live target holding that value, exactly as above. A cell that is not a
record id, names no readable record of the type, or names a record that holds
no value or several different values in the namespace stays unresolved with
that reason. Samples name the cell when the named records are this project's;
records of another project are read only when the mapping's writer and each
run's people may read that project and the record, and their failures are
reported by count with a value-free reason. A mapping whose records are its own
project's waits for the mappings that write those claims.

When the table has no date column but every relationship it holds began or
ended on one known date, such as a roster that is valid from the start of the
season, declare the date once on the entry with `valid_from_date` and/or
`valid_to_date` instead of patching each relationship afterwards. The value is
an ISO date, an ISO datetime, or a four-digit year, read with the same rules as
a cell (`valid_to_date: "2026-05-31"` covers that whole day). Every relationship
the entry materializes carries it, and rematerializing keeps it. Each bound
names a column or a date, not both; a date bound and a column bound can be
mixed. The date is recorded only on the mapping: the relationship's
`properties._tabular.mapping_id` names it, and the source row the relationship
cites is unchanged.

```json
{
  "relationship_type": "member_of",
  "source_columns": ["team_id"],
  "target_mapping_id": "<the teams mapping id>",
  "target_identity_columns": ["team_id"],
  "valid_from_date": "2025-08-01"
}
```

Map the target table first so its mapping ID exists.

Identity is scoped to the table: two tables that map the same `entity_type`
create separate entities even when their identity values match. Keep one
mapping per entity type. Put an entity's static columns and its time series in
the same table and mapping (one row per entity per timestamp, with
`aggregation: "time_series"`), or attach further observations to the existing
entities with `insert_entity_timeseries_observations`. Do not map a second
stats table onto the same type and expect resolution to merge it; resolution
contracts start disabled and need explicit configuration (see
[Configure resolution](#configure-resolution)).

On a branch, create the mapping with `X-Lodge-Branch-Id` set; a materialization
runs in the branch its mapping belongs to. Keep very large loads on Main (see
[Version control](#version-control)).

### Idempotent per-record writes

Pass `identifiers` to `create_entity` so a re-run does not duplicate objects.
Each identifier is a source key: `{"namespace": "crm_account_id", "value":
"A-1042"}`, up to 10 per entity. `namespace` is lowercase snake_case (at most
80 characters) and is registered for your tenant on first use; a namespace an
admin deactivated is refused with `422`. Values match case-insensitively with
whitespace collapsed (built-in namespaces such as `doi` and `orcid` use their
own normalization, and `phone` stores E.164 form, so `(608) 555-0101` and
`+16085550101` are one identifier).

```python
from lodge_api_client.api.ontology import create_entity
from lodge_api_client.models import EntityCreateRequest

response = create_entity.sync_detailed(
    client=client,
    body=EntityCreateRequest.from_dict({
        "project_id": project_id,
        "entity_type": "account",
        "canonical_name": "Acme Hardware",
        "properties": {"region": "Midwest"},
        "identifiers": [{"namespace": "crm_account_id", "value": "A-1042"}],
    }),
)
entity = response.parsed  # response.status_code is 201 (created) or 200 (existing)
```

| Outcome | Status | Body |
|---|---|---|
| No live entity of this `entity_type` holds any of the identifiers | `201` | The new entity, `created: true`; one identifier claim is recorded per identifier |
| Exactly one does | `200` | That entity unchanged, `created: false`; properties, name, and evidence in the request are not applied |
| They name two or more different entities | `409` | `detail.entity_ids` lists them |

The call is create-or-get, not an update: to change an existing entity, patch
its profile (`PATCH /api/ontology/entities/{entity_id}/profile`). Identifiers
are recorded only when the entity is created, so send the same full set on every
run. Matching is per entity type and per branch view: with `X-Lodge-Branch-Id`
the request sees Main's entities plus the branch's own, and a branch-created
entity is invisible from Main until the branch merges. An archived entity or a
revoked claim does not match. Concurrent requests for the same identifier wait
for each other, so they create one entity; a request that waits more than 30
seconds returns `503` and is safe to retry. A match the caller may not read
(subject scope, markings) returns `409` without the entity.

Without `identifiers`, the name is the only evidence of identity: a create that
names an active entity of the same type (ignoring case and spacing) is refused
with `409`. Concurrent creates of one name wait for each other the same way, so
two retries of one create yield one entity and a `409` naming it.

There is no entity delete through the API. `create_relationship` returns the
existing relationship for the same endpoints, type, and qualifiers, and
time-series observations accept an `idempotency_key`. Concurrent creates of one
relationship (the create route, an asserted relationship proposal, or an accept
of one proposal) wait for each other, so a retry that lands while the first is
still running finds its relationship; a wait past 30 seconds returns `503` and
is safe to retry.

### Read it back

`prop` filters use `key:op:value`, repeated for AND. Operators are `eq`, `neq`,
`contains`, `not_contains`, `gt`, `gte`, `lt`, `lte`, `in` and `not_in`
(comma-separated values), `between` (`key:between:low:high`), and `exists` /
`not_exists` (no value). URL-encode values containing `:` or `,`.

`query_entities` filters, orders, projects, and pages entities in one call;
follow `next_cursor` until `has_more` is false. `get_entity_timeseries` reads
one property's observations over a time range; `get_entity_timeseries_snapshots_batch`
reads values or bounded summaries for up to 500 entities at once.

```python
from lodge_api_client.api.ontology import query_entities

cursor = None
while True:
    page = query_entities.sync(
        client=client,
        project_id=UUID(project_id),
        entity_type="player",
        prop=["position:eq:G"],
        order_by="points:desc",
        fields=["position", "points"],
        limit=500,
        cursor=cursor,
    ).to_dict()
    for row in page["items"]:
        ...
    cursor = page.get("next_cursor")
    if not page.get("has_more") or not cursor:
        break
```

For saved video intake on Main, `GET /api/projects/{project_id}/videos` accepts
`owned_in_folder` and `after`: it returns videos and source files both created
by the signed-in caller and placed in that folder. Request a bounded `limit`
and continue with the last video ID until the page is shorter than that limit.
This lets a person save a video now and supply processing inputs later.
Use `in_folder` instead to list all accessible videos placed in a folder,
including imported videos. The source file must also be accessible.

## 5. Inspect and update an App Workspace

```ts
import { AppsApi, Configuration } from "@lodge-labs/api-client";

const apps = new AppsApi(new Configuration({
  basePath: process.env.LODGE_BASE_URL!,
  accessToken: process.env.LODGE_API_KEY!,
}));
const created = await apps.createAppWorkspace({
  appWorkspaceCreate: {
    projectId,
    name: "Operations console",
    sourceFiles: {
      "src/main.tsx": "import React from 'react';\nimport { createRoot } from 'react-dom/client';\nfunction App(){return <main>Ready</main>}\ncreateRoot(document.getElementById('root')!).render(<App />);\n",
    },
  },
});

const workspaceId = created.id;
const app = await apps.getAppWorkspace({ workspaceId });

// Send only what changed. `patch` takes a standard unified diff (git diff
// output); every other file stays byte-for-byte.
const updated = await apps.updateAppWorkspace({
  workspaceId,
  appWorkspaceUpdate: {
    expectedRevision: app.revision,
    patch: [
      "--- /dev/null",
      "+++ b/src/version.ts",
      "@@ -0,0 +1 @@",
      "+export const version = 2;",
    ].join("\n"),
  },
});
console.log(updated.revision, updated.changedFiles); // { "src/version.ts": 26 }

const one = await apps.getAppWorkspaceFile({ workspaceId, path: "src/version.ts" });
```

New workspaces must include `src/main.tsx`. To change an existing app, send
only what changed:

- `patch`: the preferred way to edit code. Send a standard unified diff, exactly
  what `git diff` prints (a/ and b/ prefixes optional). `--- /dev/null` adds a
  file, `+++ /dev/null` deletes one, and several files go in one diff. The
  apply_patch envelope (`*** Begin Patch`) is accepted as the alternative. Both
  formats are documented under "App patch formats" in the
  [operating prompt](coding-agent-prompt.md).
- `files_upsert`: the whole contents of only the files to create or rewrite
  outright. Never resend files that are not changing.
- `directories_upsert` and `delete_paths`: create empty folders, remove files.

```diff
--- a/src/App.tsx
+++ b/src/App.tsx
@@ -1,2 +1,2 @@
 import { useState } from 'react';
-const title = 'Old';
+const title = 'New';
```

Hunks are located by their context lines, so copy them from the file you just
read. The `@@ -N` line number only chooses between identical matches; a hunk
whose context appears more than once and that has no line number is rejected
as ambiguous.

Deletes apply first, then upserts, then the patch. The update is atomic: a
patch that does not apply, a delete of a path that does not exist, or a path
both written and deleted returns `422` and writes nothing. The `422` detail
names the file and the first line that did not match, and shows both accepted
formats, so fix the patch and retry instead of resending the app.
`package.json` is normalized and dependencies are derived from it, as in
Lodge's own editor. Creating an app does the same: a `package.json` in the
create request's `source_files` declares its dependencies unless the request
also sends `dependencies`, and a `package.json` that is not a JSON object with
a `dependencies` object returns `422`. The response carries the new `revision`, `changed_files`
(path to byte size), and `deleted_paths`. An update that asks for what is
already there writes nothing: the response has `unchanged: true`, the same
`revision`, empty `changed_files`, and a `note` saying so.
`GET /api/app-workspaces/{workspace_id}/files?path=` reads one file.
`source_files` on its own is the same as `files_upsert`: only the files it
names are written and nothing is deleted. Send one of the two, not both. Only
with `replace_source_files: true` is `source_files` the complete new tree; it
must include `src/main.tsx`, every existing file it omits is deleted, and
`deleted_paths` lists them. That mode cannot be combined with the other edit
fields.

On a branch, send the branch (`X-Lodge-Branch-Id`, or `lodge_branch_id` over
MCP) on every read and write. The first edit gives the branch its own copy of
the app and leaves Main untouched. Keep using the app id you already have:
responses echo it, and on the branch it reads and writes the branch's copy.

Always send `expected_revision`. Lodge returns `409` naming the current
revision when another editor saved first; reload, reconcile deliberately, and
retry. It also returns `409`, naming the files, when a whole file you send is
identical to an earlier revision of itself: that is an out-of-date copy, and
saving it would undo the edits made since. Send `restore_older_files: true`
only when undoing them is the point. Patches are not checked this way, because
they must match the current text. The response never contains credentials.

### App SDK reference

`get_lodge_instructions` returns the complete canonical `@lodge/sdk` reference
used by Lodge's own app-building agent. It is included in the default response,
so existing connections can read it without discovering a new tool or argument.
The `apps` instruction topic also includes it. Do not ask the person to supply
an SDK reference or their Lodge URL to learn these methods. The executable SDK
exports are checked against the reference; adding a method requires documenting it.

Native App Workspace code can import `uploadFile` and `uploadDocument` from
`@lodge/sdk`. The host fixes project scope and acts as the signed-in person.
`uploadFile(file, { filename?, folderId?, signal?, resumeSessionId?, onSession?,
onProgress? })` uses SHA-256-verified chunks and waits for worker-backed safety
checks. Call `getUploadLimits()` for the effective deployment limit: Azure
Defender enables files up to 50 GB; deployments without that provider retain
the existing scanner ceiling. Upload parts, quarantine and completed files
stay in Blob Storage with bounded memory and no host payload files. Save the
session ID from `onSession` for resume; selecting a different file is refused
by comparing every stored part. A page that reloads loses the session ID:
`listFileUploads({ limit? })` returns the caller's unfinished, unexpired
uploads in this branch, newest first, so the app can match the file the
person selects again by name and size and pass that ID as `resumeSessionId`.
`getFileUpload(id)` returns uncached progress;
`cancelFileUpload(id)` cancels and fences the worker. A named `folderId` selects
an authorized folder; otherwise personal uploads land in My files. See
[large file uploads](file-uploads.md) for resume, cancellation and safety-check behavior.
`uploadDocument` runs app-originated ingestion on a worker and can return a
queued job id. Published app transports do not expose arbitrary uploads.

For a complete video intake flow, call `promoteFile(file.id)` after upload and
use the returned video asset ID. `listPipelineTriggers()` exposes only enabled
webhook triggers whose administrator configured `allow_app_runs: true`.
`startPipelineRun(definitionId, triggerKey, payload, { eventId? })` validates the
declared inputs and starts the pipeline as the signed-in caller. A narrow role
can hold `pipeline.run` without `pipeline.automation.manage` or tenant admin.
This does not enable unapproved triggers or grant pipeline editing. Preserve
`eventId` across network retries, then use `getPipelineRun(id)` for uncached
step status and `cancelPipelineRun(id)` to request cancellation.
`listPipelineRuns({ active?, limit? })` finds the caller's own app-trigger runs
after a reload, newest first, each with the inputs they submitted. Only the
initiating caller can inspect or cancel through this app surface. Input asset
references still require current record access. Published app transports do not
expose this execution surface. Never embed credentials in app source or claim
that `uploadFile` alone starts processing.

A role with `asset.upload` can create new files and promote its own uploads,
without `asset.write.content` or permission to edit existing shared assets.
Use the same authorized `folderId` for `uploadFile` and `promoteFile` when a
video and its source file need a shared destination.

To let a person process a saved upload later, use
`listVideos({ ownedInFolder: folderId, limit: 500, after })` on Main. It returns
only videos and their source files created by the caller and placed in that
folder. Continue with the last video's ID until the page is shorter than the
limit. Uploading and saving a video does not require starting a pipeline.
Use `inFolder` instead of `ownedInFolder` to include all accessible videos
in the folder, including imports.

App processing triggers run in the selected project branch. A branch run uses
its own run record for audit and retry deduplication; it does not consume or
modify Main's inbound delivery ledger. File uploads and run status remain
confined to the selected branch and caller.

### Publish an app

Publish only when the person asks. First inspect the app and its intended audience.
Hosted links can be anonymous, identity-provider signed in, verified guest, or
organization-only; live data permissions still govern each viewer. Use
`get_app_publication` and `get_app_publication_access` to inspect the existing
publication and policy. `update_app_publication_access` changes the policy and
`test_app_publication_access` tests identity-provider settings. An app published
without an access policy is open only to its organization's signed-in members.
Do not broaden an app's audience without the person's instruction.

For a hosted App Workspace, read `revision` with `get_app_workspace`, then call
`start_app_publication_build` with `workspace_id` and `body: {revision}`. This
builds the exact saved Main revision using the same compiler as the editor. Poll
`get_app_publication_build` until its status is `complete` or `failed`, and show
any warnings or error. `cancel_app_publication_build` stops a pending or running
build. When complete, call `publish_app_publication_build` with the workspace and
job IDs. It checks current permissions, release policy, and revision again, and
returns the hosted URL. If the source changed, reread and build the new revision.
The default theme is `{"mode": "system"}`, which lets each viewer choose light
or dark in Lodge's colors. Add `"default_appearance": "light"` or `"dark"` to
open the app in that mode until the viewer switches; `system` follows the
viewer's device. Pass `theme` with mode `light` or `dark` and `tokens` only to
pin one mode with specific colors and no switch. Add `"logo"` (inline SVG
markup or a `data:image/...;base64` URL, at most 64 KB, no outside URLs) to show
a brand logo above the app's name on its sign-in page. Each publish replaces
the whole theme, so pass the current `logo` from `get_app_publication` to keep
it. Republishing retains the existing link. `unpublish_app` revokes it.
The lower-level `publish_app` operation remains available for a bundle already
built by the workspace compiler.

Publishing and access management need `read:apps` and `write:apps` in the
connection, plus the person's app-edit, project-data-read and tenant integration
management capabilities. The project must allow public release. A project-limited
connection is confined to its granted projects. Anyone-with-the-link publication
also requires the app source to be visible to anonymous visitors; publishing never
moves or shares the app. See [Public apps](public-apps.md) for the access modes.

For an app hosted outside Lodge, the separate `manage:external-apps` connection
permission exposes `list_external_apps`, `register_external_app`,
`update_external_app`, `update_external_app_access`, `test_external_app_access`,
and `revoke_external_app_route`. Registration grants access to eligible project
data, so choose the intended project and access policy explicitly. Anonymous
access requires `acknowledge_anonymous: true`. The caller still needs app write,
project data read, tenant integration management, and an eligible Main project.
Existing app-editing connections do not acquire this permission automatically;
reconnect or have an administrator grant it. Avoid entering identity-provider
shared secrets in an MCP conversation; use asymmetric signing keys where possible.

## 6. Operate durable resolution runs

A cross-project run compares records on the selected source branch with the
target project's Main. Send the same `X-Lodge-Branch-Id` when updating the
branch's contract, starting its run, and reading the run's status. Both
projects must be readable to the initiating user.
Use a cross-project relationship type with `identifies_same_entity=true` only
when its endpoints represent the same person or organization. A school and its
sports program use an affiliation. Each record keeps its original owner and
access rules. On a signed-in entity detail read, request
`resolved_project_id=<other project UUID>` to see the other records and the properties
each owner permits the reader to see. Deprecating the identity type withdraws
those memberships from subsequent reads.

All cross-source identity goes through resolution. Do not match people or
things across sources in a transform, function or app (by name, first name,
initials, nickname or an alias list). Materialize each source's own label or
account as its own record and let the type's contract propose candidates.
Accepted and rejected decisions persist, so every later sync keeps them.

Resolution is worker-backed. Starting a run returns quickly with a persisted
run ID. Monitor `status` and `progress`; cancel a queued or running job. Retry is
valid after failure, and resume requires the operator-selected runtime ceiling
reported by the interrupted run.

Required scopes are `read:resolution` and `write:resolution`. Reading candidate
evidence also requires the project's normal ontology data-read capability.

### Configure resolution

A type has no active resolution until a contract says how to find its
duplicates. Lodge creates a `disabled` contract for any type without a built-in
hard identifier namespace (a custom type such as `player` has none), and a run
started with only `entity_type_name` against it is refused with `422` rather
than completing with zero candidates. Create the contract explicitly.

Pick a strategy:

- `deterministic_only` merges on hard identifiers or entity-unique composite
  keys only. Use it when the source carries a stable ID, or when duplicates link
  to the same record. A type with the `operational` stratum resolves by itself
  only under this strategy, with a key that matches across sources.
- `probabilistic_auto` also blocks fuzzy candidate pairs and asks an
  adjudicator for each one: the served M3 model or, without it, the LLM judge
  (GPT-6 Luna unless the contract names another model in `llm_judge_model`,
  on an API-billed provider such as `openai` and metered to the run's tenant;
  an unavailable default falls back to the preferred Codex model where that is
  available, and every decision records which model judged). Pairs a Fellegi-Sunter stage cannot
  decide go to that adjudicator under any `review_mode`. With neither, the run still
  starts: every pair no model could decide goes to review, and the run reports
  the `human_review` engine. A pinned model that is unavailable still holds the
  run.

A composite key merges entities whose values agree on every component. Put
keys in `composite_key_config`:

```json
{"keys": [{"name": "email_and_name", "scope": "project",
  "components": [{"kind": "identifier", "namespace": "email"},
                 {"kind": "property", "path": "full_name"}]}]}
```

`scope: "project"` matches the same entity across every source table.
`scope: "source_asset"` matches only within one table, for row IDs that repeat
between tables. An omitted scope is `project` unless a component is
`source_asset_id`, `source_materialization_id` or `source_locator`. Unknown
fields are refused with an error that names the field and shows this shape,
and an update replaces the whole `keys` list. The component kinds are in
`docs/architecture/entity-resolution-runtime.md`, Composite keys.

Records that spell their own name differently in each table but link to one
thing, such as two athlete records of one person, match on a `related_entity`
component with that link's `relationship_type`. Add the property that separates
several records of one thing (sport, season), or they all merge. The component
needs a contract for one entity type, not `*`.

Two settings in the contract's `metadata_json` let people decide instead of a
model. Both can only send pairs to review, so an agent may set them:

- `"pair_review": "all"` keeps the blocking lanes below and sends every
  candidate pair to review. No model scores anything and nothing merges by
  itself. Use it for small, messy sources where nicknames and partial
  overlaps need judgment.
- `binary_fs_scorer` with `"decisions": "propose"` runs the Fellegi-Sunter
  scorer over the named `comparisons`, but turns each of its verdicts into a
  review item whose explanation starts `binary FS proposes same_entity` or
  `binary FS proposes distinct`. Work the likely matches first. It needs no
  `acknowledged_binary_entity_type`; `"decisions": "apply"` (the default)
  merges and cannot-links on its own and does.

A probabilistic contract needs a fuzzy candidate lane in
`splink_blocking_config.blocking_rules`:

| Rule | Pairs entities that |
|---|---|
| `canonical_name_normalized` | have identical names after lowercasing and stripping punctuation |
| `weak_identifier` | share a value in one of `weak_identifier_namespaces` |
| `name_trigram` | are among each other's `name_trigram_top_k` (default `5`) most similar names at or above `name_trigram_threshold` (default `0.5`) `pg_trgm` similarity. Needs no embeddings |
| `name_abbreviation` | are a one-word name and a multi-word name whose initials (every word, or first and last), first word or, from three letters, first-word prefix it is: "LM" and Lena Morrow, "Will" and William Abbott. Keeps up to `name_abbreviation_top_k` (default `5`) full names per one-word name, exact first words first. Adds to a fuzzy lane, never replaces one |
| `embedding_ann` | are nearest neighbours in the configured embedder's vectors |

When the deployment has an embedder, `embedding_ann` is added to a
probabilistic contract automatically. Without one, a contract with neither
`name_trigram` nor `allow_sql_only_blocking: true` is rejected, and the `422`
names both options. A `conflicting_property` entry in `cannot_link_rules` keeps
entities whose property values differ apart; add `"blocking": true` to also pair
entities that share the value.

`name_trigram` looks up each entity's neighbours in the trigram index on entity
names, so it produces at most `name_trigram_top_k` candidate pairs per entity
and runs in batches of `name_trigram_batch_size` (default `2000`) entities. Each
batch is checkpointed, reported in the run's `progress`, and checked for
cancellation.

Add `name_abbreviation` when a source names people or things by initials or
first names, such as a roster's manager column. Neither trigrams nor
embeddings pair "LM" with "Lena Morrow", so without it nobody is asked. Its
pairs are candidates like any other: the adjudicator or a person decides, and
that decision holds on later runs. It computes each name's keys once and
matches them by equality, so its cost grows linearly with the type.

Planning figures from a local benchmark (200,000 synthetic players
with 1,000 planted typo variants, plus 300,000 entities of another type in the
same project): about 19 minutes for the lane, with every planted pair found.
That run produced 607,000 candidate pairs at the default `top_k` of 5 and
194,000 with a blocking team rule. Lane time grows linearly with the type's
size. Candidate pairs are what the adjudicator pays for, so on a large type:

- add a `conflicting_property` rule with `"blocking": true` for a fact that
  duplicates share, such as team or birth date. `name_trigram` then skips
  neighbours whose plain-text values differ, and those pairs would be held
  apart anyway;
- keep `name_trigram_top_k` small, since the true duplicate is almost always
  the nearest name;
- raise `name_trigram_threshold` toward `0.6` when names are short or share
  common first names. A batch that exceeds 10 minutes fails with a message
  naming these settings.

This minimal contract finds typo variants of player names with no embedder, and
stores the proposed merges as candidate rows so they can be read back:

```python
import time

from lodge_api_client.api.resolution import (
    create_entity_resolution_contract,
    create_resolution_run,
    get_resolution_run,
    list_resolution_decisions,
    list_resolution_run_candidates,
    list_resolution_run_clusters,
)
from lodge_api_client.models import (
    EntityResolutionContractCreate,
    EntityResolutionRunCreate,
)

contract = create_entity_resolution_contract.sync(
    client=client,
    body=EntityResolutionContractCreate.from_dict({
        "project_id": project_id,
        "entity_type_name": "player",
        "strategy": "probabilistic_auto",
        "splink_blocking_config": {
            "blocking_rules": ["canonical_name_normalized", "name_trigram"],
        },
        "candidate_storage_policy": {
            "persist_actions": ["review", "auto_merge"],
            "retain_actions": ["review", "auto_merge"],
        },
    }),
)
run = create_resolution_run.sync(
    client=client,
    body=EntityResolutionRunCreate.from_dict({
        "project_id": project_id,
        "contract_id": str(contract.id),
    }),
)
while run.status not in ("completed", "failed", "cancelled"):
    time.sleep(5)
    run = get_resolution_run.sync(run_id=run.id, client=client)
print(run.counts["candidate_pairs_considered"], run.counts["auto_merge"])
print(run.warnings)
```

`run.warnings` names what limited the run: a blocked activation gate, entities
the embedding frontier never compared, or composite keys that match only within
one source while the type spans several. A run with zero merges and a warning
has not shown that no duplicates exist.

`apply_auto_merge` defaults to `false`: the run records its merge verdicts as
`proposed` decisions and changes no entity. Pass `"apply_auto_merge": true` only
when the run should merge unattended, subject to the contract's activation gate.

Read the results:

- `list_resolution_run_candidates(run_id, action=...)` returns each stored pair
  with `action` (`auto_merge`, `review`, `cannot_link`), `score`, and the
  adjudicator's `evidence`. The default storage policy keeps only `review`
  rows; list more actions in `persist_actions` as above to read the rest.
- `list_resolution_run_clusters(run_id)` groups the stored pairs into connected
  sets of entities that would become one.
- `list_resolution_decisions(project_id, entity_type, status="proposed")` lists
  the pending merges. Review them in batches with
  `import_review_package_actions`
  (`POST /api/admin/entity-resolution-decisions/review-package-actions/import`):
  one row per decision with `decision_id`, `action` (`accept_decision` with a
  `keeper_entity_id` that is one of the decision's two entities, or
  `reject_decision`), a `package_id` naming your review (for example
  `agent-review`), and a `note` naming the evidence. Send `apply: false` first
  to validate; the response lists every invalid row by `line`. Then send the
  same rows with `apply: true`. An applied batch either commits every row with
  one entity graph revision or changes nothing.
- Each `accept_resolution_decision` or `reject_resolution_decision` call
  compiles and activates its own graph revision under a project-wide lock, so
  the calls run one at a time and a queue reviewed call by call pays for one
  revision per decision. Use them only for a single decision. After a gateway
  error, do not resend an accept, reject or applied batch until
  `list_resolution_decisions` shows its decisions are still `proposed`: the
  server keeps working after the gateway gives up, and the first request may
  have finished.
- A batch row that names an entity another accepted row retires is refused
  during validation, because that merge supersedes the row's decision. Leave
  it out. A human cannot-link the merge would cross refuses the whole batch
  with 409 and names the conflict.
- A decision made through this connection records the person in `decided_by`
  and the connection in `decided_via` (for example `MCP: Claude`), so an
  agent's review reads as the agent acting for that person.

### Match records to another project

A run can match this project's records to the records of another project in
your organization instead of to each other. Use it when a private project and a
shared one describe the same people, for example an internal athlete list and a
public roster. Pass `target_project_id` and `link_relationship_type` with
`create_resolution_run`:

```python
run = create_resolution_run.sync(
    client=client,
    body=EntityResolutionRunCreate.from_dict({
        "project_id": private_project_id,
        "entity_type_name": "person",
        "target_project_id": roster_project_id,
        "link_relationship_type": "same_person_as",
        "apply_auto_merge": True,
    }),
)
```

Before the run, declare the link type in this project with
`create_relationship_type`: its `from_entity_type` is the run's type, and its
`to_type_project_id` is the target project. Its `to_entity_type` is the type
matched there. The run needs a concrete `entity_type_name` or a contract for
one. On a project branch, it reads its source overlay and the target project’s Main.

You need `ontology.data.read`, `ontology.data.write` and
`ontology.identity_resolution.configure` on this project and
`ontology.data.read` on the target. The worker checks the person who started
the run again when it executes, and a run whose starter has lost either project
fails without matching anything. Only records that person can read on each side
are compared, so a restricted record of the target project is never paired,
judged, stored or counted.

Candidate pairs come from the contract's own `blocking_rules`, run by the same
lanes a within-project run uses, with every pair joining a record of this
project to a record of the target:

- SQL blocks: identical normalized names, shared weak identifiers, and the
  contract's blocking property rules. A block with more than `max_block_size`
  records (default 200) is not expanded; its records of this project are
  counted in `sources_in_oversized_blocks`.
- `name_trigram`: the `name_trigram_top_k` most similar names at or above
  `name_trigram_threshold`.
- `name_abbreviation`: one-word labels against the full names they spell.
- `embedding_ann`: the nearest embeddings within `embedding_max_distance`,
  through the contract's frontier. Before blocking, the run embeds new or
  changed records of both sides with the contract's encoder: this project's in
  the run's branch, the target's on the target's Main. Only records the person
  who started the run can read are sent to the encoder. The refresh is counted
  in `source_embeddings_*` and `target_embeddings_*`, and the records each side
  had embedded when blocking ran in `embedding_ann_total_entities` /
  `embedding_ann_embedded_entities` (this project) and
  `embedding_ann_neighbour_total_entities` /
  `embedding_ann_neighbour_embedded_entities` (the target).

A contract that blocks on exact names only (`allow_sql_only_blocking`) is
refused, as it is within a project. The `embedding_ann` lane runs on the
PostgreSQL embedding index with the project embedder; a contract that names a
Lodge model asset encoder or the remote ANN backend fails the run before
blocking. `run.counts.lane_pairs` reports the pairs each lane added. When a lane
reaches its pair ceiling, `blocking_truncated` is `true` and the run links
nothing automatically: every confident match goes to review.

Each pair goes to the contract's adjudicator like any other pair, which weighs
the records' evidence, and its decision names the lanes that proposed it
(`prediction_metadata.blocking_lanes`). A cross-project run has no identifier or
saved-rule lane, so a contract whose `strategy` is `deterministic_only` or
`disabled` cannot drive one: the request returns `422`, and a run already
queued when its contract changed fails without matching.

A match is never a merge. Neither record changes, and the only rows written in
the target project are the embedding index rows described above:

- `same_entity` with `apply_auto_merge: true` creates a link of the declared
  type from this project's record to the target's record. Its decision is
  stored as a protected, closed non-merge whose `resolved_outcome` is
  `same_entity`.
- `same_entity` without `apply_auto_merge`, an uncertain verdict, and a
  specialization verdict go to this project's review queue as `proposed`
  decisions with `source_kind: "cross_project_link"`.
- `distinct` is stored as a `cannot_link` candidate only.

One record of this project is one person, so a `same_entity` verdict is linked
only when it singles one target out. When a record has more than one target the
adjudicator calls `same_entity` (two roster people who share its name and
nothing else), already holds a link or an open `same_entity` proposal to another
target, or sits in a SQL block too large to expand, none of those pairs is
linked: each goes to the review queue with `prediction_metadata.held_for_review`
(`ambiguous_target` or `oversized_block`) and, for an ambiguous target,
`prediction_metadata.competing_target_ids`. A record with one well-evidenced
match is still linked.

`run.counts` reports `blocked_pairs`, `adjudicated_pairs`, `links_created`,
`review_pairs`, `cannot_link_pairs`, `ambiguous_sources_held_for_review` and
`skipped_decided_or_in_review_pairs`. A later run skips pairs that are already
linked, that a person decided, or that still wait in review.

To remove links a run applied before this rule to a record that names several
targets, call `retract_ambiguous_cross_project_links`
(`POST /api/admin/entity-resolution-decisions/retract-ambiguous-links`):

```python
preview = retract_ambiguous_cross_project_links.sync(
    client=client,
    body=AmbiguousLinkRetractionBody.from_dict({
        "project_id": private_project_id,
        "target_project_id": roster_project_id,
        "link_relationship_type": "same_person_as",
        "dry_run": True,
    }),
)
```

It selects every link of that type whose decision a run applied itself and
whose source record holds, or is proposed for, another target of the type. A
link a person accepted or added by hand is never selected, though it counts as
one of the record's targets. `dry_run` defaults to `true` and changes nothing;
the response lists every selected pair with its `relationship_ids` and
`competing_target_ids`. With `dry_run: false` each link is deleted as
`DELETE /api/relationships/{id}` would delete it, and its decision is reopened
as a `proposed` review decision that names the competing targets, so later runs
leave the pair for a person. Send `X-Lodge-Branch-Id` to retract on a branch:
the branch's links and decisions are changed and Main is not. It needs the same
permissions as starting a cross-project run, plus `write` on each link, and
answers `409` while a resolution run of the type is active.

`accept_resolution_decision` on a cross-project decision creates the link
instead of merging. Pass this project's record (the decision's
`source_entity_id`) as `keeper_entity_id` and omit `canonical_name`. The
response has `type: "link_result"` with the new `relationship_id`. Accepting
needs `write` on this project's record and `read` on the target's record, as a
link added by hand does. `reject_resolution_decision` records that the two are
different people. Neither call compiles a graph revision for a cross-project
decision, so review these one at a time: `import_review_package_actions`, batch
adjudication, restore and specialization refuse them, and the model judge never
takes them. A
reader who cannot read the target project, or the target record, does not see
the run's candidates or decisions for it in the review queue, the agent's
review band or the corrections export. Opening the queue never closes a
decision whose record the reader cannot see: only a record the reader sees
archived closes its pending decisions.

## 7. Execute governed project operations

An operation's `required_role` is a capability grade (`viewer`, `editor` or
`admin`), not a literal project-role name. A narrow custom role can satisfy an
`editor` operation grade through its permitted operation-run capabilities;
that does not imply broad Editor access to models, schemas or pipelines.
Do not change `required_role` to an arbitrary role name such as `Reviewer`:
the operation schema does not accept custom role names there. Check the custom
role's actual capabilities and the operation's policy and effect checks before
claiming a review workflow is authorized.

Operation types turn a suggested next step into an auditable project action.
The generated SDK can define and update operation types, propose runs, monitor
their status and event history, execute an eligible run, and cancel it. These
routes use the normal `read:entities` and `write:entities` scopes and still
enforce project role, capability, branch, and subject policy.

Choose approval policy from the effect:

- Set `requires_approval: false` and `allow_auto_execute: true` only for reversible,
  deterministic project-data changes, such as creating an internal sourcing
  request from an already reviewed shortage.
- Require approval for external communication, purchasing, deletion,
  publication, or any other consequential side effect.
- Set `review_agent_output: true` on an `agent_task` operation type when a
  person must check what the agent reports before it is written. The run then
  waits in `pending_output_review` for a reviewer.
- Name who may decide with `approver_roles` (role ids or keys, for example
  `["po_owner"]`) when only some reviewers should sign off on this type, and set
  `allow_self_approval: false` when the proposer must not approve their own run.
  See [Authorization](../auth/authorization.md) for the full semantics.

To define an internal request operation, first create the operational
`sourcing_request` entity type and the
`sourcing_request_for_assessment` relationship type from that request to a
`requirement_assessment`. The request type's declared states must include
`open`. Then use the generated Python client to register one reviewed,
idempotent related-record effect:

```python
from lodge_api_client.api.ontology import (
    create_operation_type,
    list_operation_types,
)
from lodge_api_client.models import OperationTypeCreate, OperationTypeRead

name = "create_internal_sourcing_request"
existing = next(
    (row for row in list_operation_types.sync(project_id=project_id, client=client)
     if row.name == name),
    None,
)
if existing is None:
    created = create_operation_type.sync(
        client=client,
        body=OperationTypeCreate.from_dict({
            "project_id": str(project_id),
            "name": name,
            "display_name": "Create internal sourcing request",
            "target_entity_type": "requirement_assessment",
            "parameter_schema": {
                "type": "object",
                "required": ["requests"],
                "properties": {"requests": {
                    "type": "array", "minItems": 1, "maxItems": 1,
                    "items": {
                        "type": "object",
                        "required": ["name", "status", "rationale"],
                        "properties": {
                            "name": {"type": "string", "readOnly": True},
                            "status": {"type": "string", "const": "open",
                                       "readOnly": True, "title": "Status after approval"},
                            "quantity": {"type": "number", "minimum": 0},
                            "rationale": {"type": "string"},
                        },
                    },
                }},
            },
            "approval_policy": {
                "requires_approval": True,
                "allow_auto_execute": False,
            },
            "effect_schema": {"effects": [{
                "kind": "upsert_related_entities",
                "parameter": "requests",
                "max_items": 1,
                "entity_type": "sourcing_request",
                "identity_field": "name",
                "canonical_name_field": "name",
                "state_item_field": "status",
                "properties": {
                    "quantity": {"item_field": "quantity"},
                    "rationale": {"item_field": "rationale"},
                },
                "relationship_type": "sourcing_request_for_assessment",
                "direction": "related_to_target",
            }]},
        }),
    )
    if not isinstance(created, OperationTypeRead):
        raise RuntimeError(f"Operation type creation failed: {created!r}")
```

`effect_schema` is the declared write, not code supplied by an agent at run
time. Use an empty object for no graph writes; otherwise put effects in the
`effects` array. Unknown schema and effect keys are rejected. A persisted
definition with unrecognized keys fails before its adapter or state transition
runs; correct the definition before retrying it. `identity_field` makes a second approved proposal for the same named
request update its related record instead of creating a duplicate. The
approval form can edit `rationale` but cannot change the fixed resulting
`status`. Keep changing inventory, lead-time, and qualification facts in
source-backed time-series observations; a request records workflow intent,
not proof that the underlying shortage or qualification has been resolved.

Customer API keys cannot approve runs, request a revision, or invoke bulk
approval. Those reviewer decisions stay in Lodge's human approval surface. An
agent can execute only a run that the operation policy has already made
eligible, and every proposal, policy decision, effect, failure, and cancellation
remains recorded on the run.

For an internal operation type that is already configured for safe
auto-execution, propose and complete a run with the generated TypeScript client:

```ts
import { Configuration, OntologyApi } from "@lodge-labs/api-client";

const ontology = new OntologyApi(new Configuration({
  basePath: process.env.LODGE_BASE_URL!,
  accessToken: process.env.LODGE_API_KEY!,
  headers: process.env.LODGE_BRANCH_ID
    ? { "X-Lodge-Branch-Id": process.env.LODGE_BRANCH_ID }
    : {},
}));

const types = await ontology.listOperationTypes({
  projectId,
});
const operationType = types.find((item) => item.name === "create_sourcing_request");
if (!operationType) throw new Error("Operation type is not configured");

let run = await ontology.createOperationRun({
  projectId,
  operationRunCreate: {
    operationTypeId: operationType.id,
    targetEntityId: shortageId,
    parameters: { owner: "Supply chain", dueDate: "2026-10-05" },
    proposedByKind: "coding_agent",
    sourceRefs: [{ file_id: reviewedEvidenceFileId }],
  },
});
if (run.status === "approved") {
  run = await ontology.executeOperationRun({
    projectId,
    runId: run.id,
  });
}
console.log(run.id, run.status);
```

A project-scoped API key can propose an operation and execute it after approval,
but it cannot approve a pending run or edit its review parameters. An authorized
reviewer makes those decisions in Lodge's Approvals view, including the approval
dialog inside an App Workspace. Keep the run ID, poll its status, and execute it
only when the status becomes `approved`; a `403` from an approval endpoint is a
governance boundary, not a signal to retry with a different agent action.

For idempotent agent workflows, give the operation type an effect schema with a
stable identity key, then list the target's existing runs before proposing a
new one. Treat `409` as a request to load the open run and continue monitoring
it rather than creating a duplicate.

Send an `Idempotency-Key` header (1-200 characters, a UUID per intended run)
with `POST /api/ontology/operation-runs`, especially with `execute: true`.
Creating and executing commits the run first and then applies its effects, and
a finished run no longer blocks a new one on its target, so a plain retry after
a timeout creates a second run and applies the effects twice. With the key, a
repeat of the same request returns the original run in its current status
(waiting out an execution still in progress) and executes nothing again. The
same key with a different operation type, target, parameters, connector, source
refs, `execute` flag, or branch is refused with `409`. Keys are scoped to the
project and the caller. The MCP tool takes it as `idempotency_key`, and the
SDK as `applyOperation(name, { targetEntityId, idempotencyKey })`.

When an approval determines a related object's lifecycle state, declare the
outcome as a fixed parameter, not a reviewer-editable choice. For example, a
sourcing-request operation can declare `requests.items.properties.status` as
`{"type":"string","const":"open","readOnly":true,"title":"Status after approval"}`
and put `"state_item_field":"status"` on its `upsert_related_entities` effect.
The pending approval shows the proposed state without letting the reviewer
change it; executing the approved run then records the related object's state
transition. The effect rejects values outside the related entity type's
declared operational states. `readOnly` also protects nested parameter values
in the run-edit API. Use `enum` for finite inputs that reviewers are allowed
to change, such as a classification decision.

When each item also belongs to other existing records, add `item_links` to the
effect. Each entry links every item to a record it names by entity id
(`"match":"id"`) or by a key property (`"match":"property"` with
`match_property`), for example a reservation to its part:
`{"relationship_type":"reserves_part","entity_type":"part","item_field":"part_number","match":"property","match_property":"part_number"}`.
See [Pipelines](../capabilities/automation.md#linking-each-item-of-a-collection-to-other-records)
for the full contract.

## 8. Connect a source

To change what a saved connection reads, open it on Connections and press **Change what's
synced** (or **Change settings**), or `PATCH /api/connectors/{id}` with `config_json`. Do not
delete it and connect again. The login's owner, signed in themselves, may pick anything the
login can read. An API key, an agent or a teammate stays inside what the owner chose. The
settings in the type's `fixed_settings` say where the key is sent, so they change only by
connecting a different login.

A connection is a sign-in to an external system and the people allowed to use
it. It has no schedule and never syncs on its own: data comes in only when a
pipeline whose connector step uses it runs (section 9). Providers that use
OAuth, such as Google Drive or Gmail, need one person to authorize the
connection in the project’s **Connections** page. Use MCP `get_connection_link`
to get the provider-specific URL, or link to the project research page with
`agent=closed` and `page` set to the URL-encoded
`/projects/{project_id}/connections?type={connector_type}`.
The browser handshake cannot run from an API key. Everything after authorization can be scripted: configuration and
status here, syncing through pipeline runs. An owner can open an existing
Gmail connection's **Manage permissions** page to change project sharing and
unattended use or reconnect to grant sending. A permission the login's Google
grant already covers, such as editing Calendar events, is allowed with a save
and no reconnect. When a login stops working or cannot see the files its
connections read, its owner presses **Sign in again** on the login, on one of
its connections, or in **Manage connected accounts**. Lodge updates that same
login in place, restarts the connections its errors stopped, and syncs every
connection on it; nothing is re-picked and no second login is made. Sources that take credentials
directly, such as a database or an HTTP API key, can also be created with the
key. Required scopes are `read:connectors` and `write:connectors`.

```ts
import { Configuration, ConnectorsApi, DataApi } from "@lodge-labs/api-client";

const configuration = new Configuration({
  basePath: process.env.LODGE_BASE_URL!,
  accessToken: process.env.LODGE_API_KEY!,
});
const connectors = new ConnectorsApi(configuration);
const data = new DataApi(configuration);

// The connector a person authorized in Lodge.
const [mailbox] = await connectors.listConnectors({ projectId });
const spec = await connectors.getConnectorType({
  connectorType: mailbox.connectorType,
});
console.log(spec.configSchema); // the accepted config_json fields
console.log(spec.scopeFields); // the fields that choose what it reads

await connectors.updateConnector({
  connectorId: mailbox.id,
  connectorUpdate: {
    displayName: "Lead alerts",
    configJson: { ...mailbox.configJson, query: "from:alerts@example.com" },
  },
});

// After a pipeline that uses the connection has run (section 9):
const history = await connectors.listConnectorSyncJobs({
  connectorId: mailbox.id,
});
console.log(history[0]?.status, history[0]?.processedFiles, history[0]?.errorMessage);

const documents = await data.listDocuments({ projectId, limit: 50 });
const chunks = await data.listChunks({
  documentId: documents[0].id,
});
```

The connection row reports `status`, `consecutiveFailures`, and `lastErrorKind`,
and `waitingEvents` with `waitingReason` when received input waits because no
running pipeline reads it (`no_listener`, or `listener_paused` with
`waitingPipelineId`).
A failed sync job carries `errorCode` `ai_not_configured` when the work needed
an AI model the organization has not connected. Retrying does not help: a
organization administrator connects a model and key in AI settings (`/admin/ai`),
then the next run succeeds.
On a branch (`X-Lodge-Branch-Id`), a connection that belongs to Main keeps its
id after the branch edits it: reads, setup, sync history, Drive browsing and
pipeline steps that name the Main id resolve to the branch's working copy.
To sync it, start a run of a pipeline that uses it; to sync it on a schedule,
give that pipeline an interval or cron trigger. `listConnectorPipelines` lists
the pipelines you can see that use it, and `createConnectorPipeline` (with a
`name`, placed by `X-Lodge-Library-Folder`) creates one with its sync step and
the start that reads what it receives. Any number of pipelines may use
one connection. `GET /api/connectors/sync-schedules?project_id=` answers the
same for every connection in the project at once: each connection you can see,
the pipelines you can see that sync it, how each starts (`interval_minutes`, or
`schedule` and `timezone` for cron) and when each start fires next
(`next_fire_at`), plus the live tables the connection's syncs wrote that you
can read (for a spreadsheet, one per tab, with `row_count` and `updated_at`).
`can_see_pipelines` is false when you lack `pipeline.read`, so empty lists then
mean hidden, not unsynced. A personal login can run its owner's own unattended pipelines;
other people's pipelines need shared access and unattended-use consent. Only
the login owner can set up or resume a pipeline that syncs a personal login.
Disconnecting a connection and purging its ingested data are
deliberately not available to API keys. Switching which login a connection signs
in with, and removing a login, also stay with a person in Lodge: logins can only
be listed from a signed-in session. To move a connection onto a teammate's
login, a person asks that teammate from **Switch login** in Connections; the
teammate answers with one of their logins that can serve every source in the
request, or signs in to the provider from the request itself, and the
connection keeps its setup. Only people who can add logins to the project can
be asked.
Asking and answering are not available to API keys either. To replace a pasted
key or password on the same connection, use `rotateConnectorCredentials`. A
new key must belong to the same account, workspace, tenant or database as the
old one. When it belongs to a different one, Lodge keeps the old key and
answers 409 with `reason: "login_identity_changed"`, `old_identity` and
`new_identity`. Only the person who entered the key can confirm that switch, in
Lodge, because it can hide from the connection everything shared only with the
old account. Tell the person what changed rather than retrying.

## 9. Build a pipeline

Choose the pipeline's shared Library folder before creating it. Read the
`library` instruction topic for folder discovery, creation and move previews.
The creation header `X-Lodge-Library-Folder` is `x_lodge_library_folder` in MCP
and the generated Python client, or `xLodgeLibraryFolder` in TypeScript.
Connector workers and pipeline steps create new outputs in the pipeline's
output folder. Set `output_folder_id` on the definition to send outputs to a
shared folder other than the pipeline's own; leave it null to keep them beside
the pipeline. A step can name its own shared folder with `output_folder_id` in
its node `config`; its new outputs land there, and a step without one uses the
pipeline's destination. Saving refuses a step folder in My files, in the trash
or outside the project, naming the step. A step folder that is later trashed or
made private sends that step's outputs back to the pipeline's destination.
Existing output placements and all input asset IDs remain
unchanged, and a folder is not a dynamic pipeline input selector. Do not place shared
automation in My files expecting private output.

Native apps execute only webhook triggers explicitly configured with
`allow_app_runs: true`, through `listPipelineTriggers` and `startPipelineRun`.
The caller needs `pipeline.run`, not pipeline authoring or tenant administration.
Validate input asset access, reuse `eventId` across retries, report progress with
`getPipelineRun`, recover a run after a reload with `listPipelineRuns`, and
expose `cancelPipelineRun`. These app controls are confined
to the initiating caller's runs and do not start arbitrary manual/training runs.
For the management **Run with inputs** endpoint, a selected project branch
stores the event ID and payload on its branch-owned run and does not consume
Main's live delivery event. Retry the same event ID with the same payload.
An approved intake may place pipeline markers on a video and source file both
uploaded by that caller with `asset.upload` and `pipeline.run`. This authority
is checked again when the marker step executes, including trigger approval and
workspace write restrictions; it does not permit direct timeline editing or
annotation of another person's uploads.


With a source connected, a pipeline turns what it delivers into governed
records. The pieces are: a **function** (sandboxed Python that transforms inputs
into DataTable, document, or file outputs), a **pipeline definition** that
chains connector sync, functions, and materialization with triggers, and a
**tabular mapping** that projects a DataTable into ontology entities. Functions
and pipelines use `read:pipelines` and `write:pipelines`; mappings use
`read:entities` and `write:entities`.

These routes also require the key's owner to hold the matching tenant
capability (`tenant.pipeline.manage` for pipelines and agent tasks,
`tenant.ontology.manage` for functions and mappings). The key exercises that
authority only inside its granted projects; a `403` naming the capability
means the owner lacks it, not that the key is misconfigured.

**Every Python transform must name its sources.** Return a `__lodge_row_sources`
column holding, for each output row, a JSON list of the input rows it was built
from. Every input DataFrame has a `__row_id` column to name them with:

```python
import json


def transform(inputs):
    leads = inputs["leads"]
    out = leads[["lead_id", "title"]].copy()
    out["__lodge_row_sources"] = [
        json.dumps([{"input": "leads", "row_id": row_id}]) for row_id in leads["__row_id"]
    ]
    return out
```

For a row folded from several rows, list them all. To open a value at its exact
column too, put `{"<output column>": [{"input": "leads", "column": "<input column>"}]}`
as JSON in a `__lodge_column_sources` column on the first row. Without row sources,
nobody can follow a value past this step to the row or spreadsheet cell it came from.
`create_transform` and `update_transform` return the problem in `warnings`. Treat
that warning as an error: fix the code with `update_transform`, which edits the
transform in place and keeps its output table, pipeline steps and mappings, then
run it again. SQL transforms are traced by Lodge and need nothing.

Function source runs in an OS sandbox with no network access and no writable
filesystem outside its own job directory. Lodge also checks the source when a
function is created, edited, previewed, or run, and refuses code that reaches
past its inputs: opening a path or URL (`io.open(path)`,
`pd.read_csv('/data.csv')`, `frame.to_csv('/tmp/out.csv')`, `Image.open(path)`),
unpickling, evaluating strings as code, importing network, database, or process
modules, interpreter internals such as `__builtins__`, `__globals__`, or
`len.__self__`, and `str.format` templates that are not constants or that look up
underscore names (`'{0.__class__}'`). At run time, `getattr`, `hasattr`,
`setattr`, and `delattr` refuse any attribute name that starts with `_`, however
the name was built. Ordinary methods on your own
values are allowed, including `rows.remove(x)`, `buffer.write(text)`,
`frame.to_csv()` with no path, and `frame.to_excel(io.BytesIO())`. Read file
inputs from `content_base64` or `open_input(staged_path)`, read and write
`io.BytesIO` or `io.StringIO` buffers, and return outputs in the manifest.
Creating or editing a refused source returns `422`, and previewing it returns
`409`. Both errors name the line, the construct, and the allowed alternative.

```ts
import { AutomationApi, OntologyApi } from "@lodge-labs/api-client";

const pipelines = new AutomationApi(configuration);
const ontologyApi = new OntologyApi(configuration);

const fn = await pipelines.createFunction({
  functionCreate: {
    projectId,
    name: "normalize_leads",
    sourceCode: [
      "def run(context):",
      "    rows = [",
      "        {'lead_id': r['id'], 'title': r['title'].strip()}",
      "        for r in context.get('inputs', [])",
      "    ]",
      "    return {'outputs': [{'asset_kind': 'datatable', 'display_name': 'Leads', 'rows': rows}]}",
      "",
    ].join("\n"),
  },
});
// Executes the source without creating runs, lineage, or assets.
const preview = await pipelines.dryRunFunction({
  functionId: fn.id,
  functionDryRunRequest: { inputs: [{ id: "L-1", title: " Example lead " }] },
});

const nodeTypes = await pipelines.listNodeTypes();
const pipeline = await pipelines.createPipelineDefinition({
  managedPipelineDefinitionCreate: {
    projectId,
    name: "Lead alerts to leads",
    nodes: [
      {
        nodeKey: "sync",
        nodeType: "connector_sync",
        // "pipeline": this run pulls the connection itself.
        config: { connector_id: mailbox.id, dispatch_mode: "pipeline" },
      },
      {
        nodeKey: "normalize",
        nodeType: "function_run",
        config: { function_id: fn.id },
        dependencies: [{ nodeKey: "sync" }],
      },
    ],
    triggers: [
      { triggerKey: "manual", triggerType: "manual", displayName: "Manual", config: {} },
      {
        triggerKey: "hourly",
        triggerType: "interval",
        displayName: "Every hour",
        config: { interval_minutes: 60 },
      },
    ],
  },
});

let run = await pipelines.startPipelineRun({
  definitionId: pipeline.id,
  managedPipelineRunStartRequest: { triggerKey: "manual" },
});
// awaiting_approval parks the run at an operation approval gate; it resumes after review.
while (!["succeeded", "failed", "blocked", "cancelled", "skipped"].includes(run.status)) {
  await new Promise((resolve) => setTimeout(resolve, 5000));
  run = await pipelines.getPipelineRun({ runId: run.id });
}
const events = await pipelines.listPipelineRunEvents({
  runId: run.id,
});
```

`listPipelineRunEvents` returns the run's newest events (up to `limit`, max
2000), oldest first. To read further back, pass the first returned event's id
as `before`. Pass `nodeKey` to read one step's events.

A **Find records** step (`node_type: "ontology_query"`) never truncates its
result. `config.limit` caps how many records the step may carry: the default is
1,000 and the maximum is 50,000. This holds for `record_kind: "objects"` (the
default) and `record_kind: "actions"`. When more records match than `limit`,
the step fails with an error that states the limit it hit; raise `limit` (up to
50,000) or narrow the filters, then run it again. A step that matches exactly
`limit` records succeeds. Records the pipeline actor may read but not export
are not counted toward the limit.

A pipeline can read action history directly with a **Find records** step. Use
`node_type: "ontology_query"` with `config.record_kind: "actions"`; the output
role is `ontology_operation_runs`, and each row contains the persisted action
fields from the operation-run API. Optional `action_type_id` and `action_status` filters
select the records. `created_from` is an inclusive timestamp and
`created_before` is exclusive; both require a time zone, for example
`2026-11-01T00:00:00Z`. The default limit is 1,000 and the maximum is 50,000.
The complete output is also limited to 32 MiB per step. If either limit is
exceeded, the step fails rather than silently dropping records; use time
windows or other filters to read a smaller range. The step reads the
selected branch's action history as the pipeline actor and preserves the
original records' export, graph-input, and model-input access requirements.
Each API key that authored or started the run must retain `read:entities` for
the project; an API key reading the saved output also needs that scope.

Functions that need packages outside the built-in environment run their preview
in a worker. After package approval, POST to
`/api/ontology/functions/{function_id}/dry-run-jobs` with the same preview
inputs. The response has HTTP 202, a job ID, and a `Location` header. Poll that
URL for its status, phase, result, or error;
POST to the same URL followed by `/cancel` to request cancellation. The job
belongs to the requesting person and project. Requirements use public PyPI
package names and may include version constraints.

The first run of a pipeline whose function produces a new DataTable ends
`succeeded` with `aggregateCounts.ontology_unmapped_tables` and an
`outputAssets` entry with `role: "pipeline_border_unmapped_table"` for each
table that is not on the Data Map yet. The data arrived; the table just has
no mapping. Take the table ID from that entry's `asset_id`, create the mapping
below, and start the run again. Later runs materialize the mapping as part of
the run. A document output with no extraction setup at all is reported the same
way, as `aggregateCounts.ontology_unconfigured_documents` and an entry with
`role: "pipeline_border_unconfigured_document"`. A run still ends `blocked`, with
`aggregateCounts.ontology_contract_blockers` and a `terminalErrorSummary`, when a
mapping exists but is stale or its source is unreadable, or when a document's
extraction setup was started but left incomplete.

A pipeline's connector step syncs its connection when the run reaches it.
Other starts that follow a connection: `connector_completion` (with
`config.connector_id`) starts after another pipeline syncs that connection, and
`connector_event` (with `config.connector_id`) starts when the connection
receives webhook events, which that run's connector step then reads. Saving a
pipeline is refused with `403` when its owner cannot use a connection its
enabled connector steps name.

`listNodeTypes` is the node registry: each entry names its required config,
ports, and outputs, so read it rather than guessing a node's shape. Every
definition change writes a new immutable version (`listPipelineDefinitionVersions`).
Use `pausePipelineDefinition`/`resumePipelineDefinition` to stop and restart a definition's triggers, and `cancelPipelineRun`
to stop a run; the cancellation is recorded on the run.

A step whose inputs this caller cannot verify still shows its status, but its
run read carries `content_withheld_reason: "inputs_not_verified"` with its
counts, error samples and input fingerprints emptied. `listPipelineRunEvents`
withholds the same: that step's events keep only `node_type` and `attempt`,
and run-level events drop the summed `row_count` and `processed_files`. Report
a withheld step as not readable by this caller, not as an empty result.

Project the DataTable into entities with a tabular mapping. Profile the table
first so the mapping names real columns, then materialize and poll the
worker-backed run:

```ts
// Column names, types, and sample values for choosing identity and name columns.
const profile = await ontologyApi.createTableOntologyProfile({
  tableId,
});
const mapping = await ontologyApi.createTabularOntologyMapping({
  projectId,
  mappingCreate: {
    datatableId: tableId,
    mappingConfig: {
      entity_type: "lead",
      display_name: "Lead",
      stratum: "world", // required when the mapping creates the entity type
      identity_columns: ["lead_id"],
      name_column: "title",
    },
  },
});
let materialization = await ontologyApi.materializeTabularMapping({
  mappingId: mapping.id,
  materializeBody: {},
});
```

A mapping is validated against the table schema and creates any missing entity
type through the normal approval path; a `422` names the field that did not
validate. Materialization is cancellable with
`cancelTabularMaterializationRun`.

Agent tasks (`/api/admin/pipelines/agent-tasks`) define reusable goals for the
in-product agent step of a pipeline. They can be created, read, and edited
with the key; the agent itself runs inside Lodge under the pipeline's
governance.

Some pipeline controls stay in Lodge: approving package access for function
code, archiving a pipeline definition, purging or repairing mapping output, and
the connector-attached downstream-transform editor.

## 10. Arm an operational rule

An operational rule proposes or executes an operation type when an entity
changes state, dwells in a state, changes a property, enters a zone, or when a
schedule fires. New rules are saved disarmed. Arm a rule only after its
operation type's approval policy is right for unattended work: a rule that
proposes a run still waits for a reviewer when the operation type requires
approval. These routes use `read:entities` and `write:entities`.

When a rule executes a function-backed operation, the operation is queued on a
worker after its firing is committed. Its run shows execution progress and
records success, failure, or cancellation. A cancellation requested while the
function is running discards its effects before they commit; the sandbox may
finish its current computation before the run reaches `cancelled`. By default,
the action sandbox allows 30 seconds of CPU time and 45 seconds of wall time,
plus 16 seconds of each for every whole megabyte of input the function reads
(inline rows and staged files alike). Pipeline function steps get the same
budget. A function stopped by a limit fails with a message that names it, the
limit it reached, and what to change. To give a rule's function more time, set the operation
type's `adapter_config.max_runtime_seconds` to an integer from 46 through 420.
That value sets both the CPU-time budget and the wall-time limit; CPU time is
summed across threads. The worker releases input locks while the function runs,
then checks the inputs and permissions again before committing its effects. If
the inputs or function changed, the run fails and must be proposed again.
Extended runtimes require a worker-backed operational rule. Approved package
environments have a 2 GiB address-space limit; other inline functions have a
512 MiB limit. Approval policies continue to apply.

To save tables returned by a function-backed action, set
`adapter_config.save_tables: true` and return an output such as
`{"asset_kind":"datatable","display_name":"Scenario","rows":[{"day":1,"cost":12.5}]}`
in the function's `outputs` array. Each table output creates a new table on the
action's branch; the action result contains the table ID and row count, not a
copy of the rows. The authorizing person must be able to write assets, and
any originating API keys must have `write:documents`. The new table keeps the
read and export restrictions of the action's inputs. Its table, provenance,
and the action's effects commit together; cancellation or a failed output
rolls them back. Function previews still report `context.run.dry_run: true`;
an action configured to save tables receives `false`.

A PNG or WebP file output can publish itself as a project map overlay by adding
`geo_overlay` to the output:

```json
{"asset_kind": "file", "filename": "noise.png", "content_type": "image/png",
 "content_base64": "...",
 "geo_overlay": {"key": "noise_contours", "label": "Modelled noise (dBA)",
                 "bounds": [-77.62, 37.05, -77.58, 37.08], "opacity": 0.75,
                 "draw_order": 10,
                 "legend": {"title": "dBA",
                            "stops": [{"color": "#fde725", "label": "55"},
                                      {"color": "#21918c", "label": "65"}]}}}
```

The declaration is checked before the file is stored, and a bad declaration
fails the output. A re-run replaces the overlay under the same key. Overlays
belong to Main, so a function that runs in a branch cannot publish one. The
same overlay can be published over HTTP with
`PUT /api/network/geo/overlays/{project_id}/{key}`, body `{"file_id", "label",
"bounds", "opacity", "draw_order", "legend", "entity_id"}`. See
[Network workspaces](../capabilities/network-workspaces.md#map-overlays).

Table cells may contain null, string, boolean, or numeric scalar values; a
column must use one type, except that integers and floats may be mixed when
the integers remain exactly representable. Reserved internal column names,
out-of-range integers, non-finite numbers, and nested objects or arrays are
rejected. An empty table needs an explicit `columns` array. The sandbox limits
the returned manifest to 40 MiB; `emit_output` can instead produce up to
512 MiB of outputs in total, subject to the function's memory and time limits.
Each emitted table output creates a separate table; it does not append a chunk
to an earlier output. Use the table upload API's chunked append for datasets
that exceed the function output limit.

Time-series inputs can be backed by another table. Functions that read those
inputs require `read:documents` on each originating API key, and the resulting
action and table retain the backing table's access restrictions. An action
result returned with `result_withheld: true` is not an empty result: its inputs
are unavailable to the reader. Older actions with temporal inputs recorded
before source evidence was captured must be run again to produce a readable
result with verifiable access. A failed function action without a retained
input receipt also withholds its error and event details, since they may quote
restricted inputs. The complete failure remains in the audit record.

```ts
const rule = await ontology.createOperationalRule({
  operationalRuleCreate: {
    projectId,
    name: "Triage new leads",
    entityType: "lead",
    triggerKind: "state_entered",
    triggerConfig: { state: "new" },
    operationTypeId: operationType.id,
    parameterBindings: { owner: "Sales" },
  },
});
await ontology.setOperationalRuleEnabled({
  ruleId: rule.id,
  setRuleEnabledRequest: { enabled: true },
});
const firings = await ontology.listRuleFirings({
  ruleId: rule.id,
});
```

For an overdue check, set `triggerKind` to `schedule`, use a cron expression
such as `*/30 * * * *` in `triggerConfig.schedule`, and set the condition to
`{ property: "response_due", op: "lt", value: { relative: "today" } }`.
`today` uses the IANA timezone in `triggerConfig.timezone` (UTC by default).
Use `{ relative: "now" }` with timezone-aware ISO datetime values; dates and
datetimes are compared separately. Fixed ISO dates, timezone-aware ISO
datetimes, and numbers are supported too. A scalar `"today"` is not a dynamic
date and is rejected for ordered comparisons. Use rule simulation before
arming, and check its firing history for proposals and refusals.

## Remove and correct records

Every create or edit in the public contract has a matching removal, under the
same write scope and the same role checks as the write. Each one takes
`X-Lodge-Branch-Id`: on a branch the removal is recorded on the branch (a Main
record is hidden there and stays on Main until the branch merges).

| Record | Operation | What it does |
| --- | --- | --- |
| Entity | `delete_entity`, `restore_entity` | Archives it; default reads stop returning it. Restore undoes it. |
| Relationship (including one dated interval) | `delete_relationship` | Removes the edge. On Main this cannot be undone through the API, and the audit event keeps the whole edge. |
| One dated property entry | `delete_entity_timeseries_observation` | Removes one observation by `observation_id`; the current value is recomputed. On a branch, an entry owned by Main answers `409`. |
| Document | `delete_document` | Soft delete within the retention window. |
| App Workspace, spreadsheet workspace | `delete_app_workspace`, `delete_spreadsheet_workspace` | Archive the app; delete the sheet. |
| Connector | `delete_connector` | Disconnects it; only its connection owner may. |
| Operational rule | `delete_operational_rule` | Disarms and archives it; firing history stays. |
| Operation type | `delete_operation_type` | Archives it; `409` while an active rule proposes it. |
| Entity or relationship type | `deprecate_*_type`, `undeprecate_*_type`, `delete_*_type` | Deprecate a type that has been used; delete one created in error. |
| Tabular mapping | `retire_tabular_mapping` | Stops materializing; written entities stay. |
| Tabular mapping's automatic runs | `pause_tabular_mapping`, `resume_tabular_mapping` | Stops scheduled, sync and pipeline re-runs and cancels the queued ones; the mapping stays active and `materialize_tabular_mapping` still runs it. Resume undoes it. |
| Function | `archive_function` | Archives the function. |

Find a dated entry's id by reading the property at raw granularity:

```python
from lodge_api_client.api.ontology import (
    delete_entity_timeseries_observation,
    get_entity_timeseries,
)

series = get_entity_timeseries.sync(
    entity_id=person_id, property_name="location", client=client,
    granularity="raw", start=start, end=end,
)
wrong = next(p for p in series.points if p.valid_from and p.valid_from.year == 2022)
delete_entity_timeseries_observation.sync_detailed(
    entity_id=person_id, property_name="location",
    observation_id=wrong.observation_id, project_id=project_id, client=client,
)
```

To set one property on many entities, call `update_entity_profiles_batch`
(`POST /api/ontology/entities/profiles/batch`) with up to 500 items. Each item
passes the same checks as a single profile edit (including the branch fork)
and reports its own `status`, so one refused entity does not fail the batch.

Every entity write (create, profile edit, bulk edit, spreadsheet mapping load,
and operation effect) checks each property the entity type declares against its
declared type. Unambiguous values are
normalized: a numeric string becomes a number, `"true"` or `"false"` a
boolean, a date or datetime ISO 8601, and a WKT or GeoJSON geometry WKT. A
property declared `json` holds a structured value (an object such as a route
plan, an array, or a scalar) and stores it as given; a string sent to it stays
a string. Declare a value with internal structure `json`, not `string`: a
`string` property refuses an object. A `json` property cannot be
`temporal: true`. A
value that would need a guess (`"12 kg"`, `"yes"`, `"07/04/1983"`), an enum
value outside `enum_values`, a URL that is not http(s), or a fraction for a
number declared `integer: true` is refused with 422. The message names the
property, its declared type, the value received, and an example. A spreadsheet
mapping load fails that row instead (the run's `failures` carry the message),
and an operation effect fails its run with 409 and writes nothing. A property
the type does not declare is refused: declare it first, and every new
property states `temporal: true` or `false` (ask whether its value can differ
for the same record on two different dates). A name an active spreadsheet
mapping writes onto the type, or one the edited record already holds, is not
new and is accepted. A property marked
`temporal: true` takes dated values only (see
[Entity time series](entity-timeseries.md#temporal-properties)), and its
`value` is type-checked the same way. An operation effect that sets one
records a dated change, keeping the value it replaces in the history: the new
value holds from the moment the run executed, or from the `valid_from` the
effect binds (`{"value": {"parameter": "stage"}, "valid_from": {"parameter":
"since"}}`). Stored values are never rewritten.

A flat value that would replace a different value an entity already holds is
refused with 422, because a value that changes is either a correction or a
change over time and only the writer knows which. When the old value was a
mistake, repeat the profile edit with the property in `corrects`. When the
fact changed, record the change: `POST
/api/ontology/entities/{entity_id}/properties/{property_name}/changes` with
the new `value` and `changed_on` (and `previous_since` when the old value's
start is known). In one step it makes the property time-varying on its type,
keeps the old value in the entity's history, and dates the new one.

## Version control

Branches work like Git for the whole project; [Version control](../capabilities/version-control.md)
explains each term. Through the public contract an agent can create a branch,
write to it, review its changes, stage them, and commit. Merging into Main
needs one more grant, `merge:branches`. It is off by default on an issued key
and checked by default when a person approves an app through OAuth. Either
way it never widens the person's role: a role that cannot merge is refused.
Without it an authorized operator runs **Check & merge** in Lodge; with it the
agent can start that same Check & merge through the API (step 5).

1. Create the branch without `X-Lodge-Branch-Id` (see
   [Issue a project key](#1-issue-a-project-key)), then send that header on
   every write that belongs on the branch.
2. Review the branch with `GET /api/admin/pipelines/branches/{branch_id}/changes`.
   Filter with `state` (`untracked`, `modified`, `deleted`, `staged`,
   `committed`), `kind`, or `search`, and page with `limit` (at most 100) and
   `offset` until `has_more` is false. This review does not run the readiness
   checks: `ready: false` with `checks_deferred: true` is expected and is not a
   failure. A `foreign_facts` check, when present, lists kinds of facts the
   branch wrote on existing Main records; on merge the branch's values replace
   Main's for those facts.
3. Stage finished changes in bulk with
   `POST /api/admin/pipelines/branches/{branch_id}/changes/stage`
   (`stage_branch_changes` in the SDKs). Send `{"staged": true}` (or `false`
   to unstage) with either:
   - `change_ids`: up to 1,000 change ids from the review, or
   - `"all_matching": true`: every change matching the review filters
     `state`, `kind`, and `search` whose current version is not committed
     yet. With no filter, the whole branch is staged with one write, whatever
     its size. Add `limit` (at most 10,000) to flip only the first that many
     matching changes in review order.

   The response gives `applied`, the number of changes whose staged state
   changed (already staged ones are not counted, so a retry is safe), and
   `skipped`, every selected change with no current version, which cannot be
   staged. `404` names listed ids that are not on the branch; `409` means a
   branch job (merge, delete, rebase, revert) is running. Leave scratch work
   unstaged. `PATCH /api/admin/pipelines/branches/{branch_id}/changes/{change_id}`
   with `{"staged": true}` still stages a single change.
4. Commit with `POST /api/admin/pipelines/branches/{branch_id}/commits` and a
   concrete `message`. A public API commit holds at most 10,000 staged
   changes, because it runs inside the request and its cost grows with every
   staged change; a larger one returns `409` and leaves the staging as it
   was. Commit a larger branch in parts: unstage everything with
   `{"staged": false, "all_matching": true}`, then repeat
   `{"staged": true, "all_matching": true, "limit": 10000}` followed by a
   commit until `applied` is `0`. Each part is its own commit
   and the merge takes them all. Only committed work can be merged, so commit
   everything intended for Main before handing off.
5. Merge. With `merge:branches`, start Check & merge with
   `POST /api/admin/pipelines/branches/{branch_id}/merge` and
   `{"expected_commit_id": "<the commit you reviewed>"}`. It is the same path as
   the button in Lodge: the readiness checks run first and refuse the merge on
   a conflict or a failed check, then the merge, its post-merge verification
   and its alerting run exactly as they do for an operator. The response is
   `202` with the run; poll `GET /api/admin/pipelines/branch-runs/{run_id}`.
   Retrying while the run is active returns the same run, and retrying after
   it succeeded returns the finished run with `200`, so a lost response never
   starts a second merge. `409` means the merge was not started: the branch has
   no commit, another branch job (delete, rebase, revert) is running, or the
   latest commit is not `expected_commit_id`. A `403` naming `merge:branches`
   means the key was not granted the permission: hand the branch to the
   operator for **Check & merge** instead and tell them it is committed and
   ready. The run records the key (`report.requested_via`) and its owner
   (`requested_by`), and the merge's audit events carry the same key id.
   The same limit follows work the key starts or writes inside Lodge: an
   agent task, pipeline, operation type or rule the key creates or edits
   (including when a schedule or trigger runs it later), and a pipeline or
   operation run the key starts all remember the key, and Lodge's own agent
   refuses to merge for them unless the key holds `merge:branches` at that
   moment. Lodge's chat is not available to API keys.
   Either way, read the outcome from the run, or from the review endpoint's
   `latest_run`: `status` moves from `queued` and `running` to `succeeded`,
   `failed`, or `cancelled`. On a failure, `error` gives the reason (for
   example `branch checks failed: no_live_name_conflicts`) and `report.checks`
   lists every readiness check with its `status` and `detail`;
   `report.flip_recheck`, when present, lists records Main changed while the
   merge ran. Fix what the checks name on the branch (rebase, revert, or edit
   and commit again), then merge again; report checks you cannot fix to the
   operator with their details intact. `GET /api/admin/pipelines/branches?project_id=...`
   shows the branch as `merged` once it has merged.
6. A succeeded merge also carries its post-merge verification: `latest_run.verification`
   (the same result as `latest_run.report.verification`, summarized). `status`
   is `verified` (Main reads what the branch showed for every sampled record),
   `differences` (the run's `stage` is `completed_with_differences`;
   `differences` and `reference_problems` list each one, and `residual_rows`
   counts changes that were not merged and may explain some), `error` or
   `interrupted` (the check did not finish; the merge stands unverified), or
   `pending` while it runs. On `differences`, report every listed difference to
   the user verbatim and stop: do not retry, re-run, or undo the merge, and do
   not rewrite the data to make the difference go away. The merge is already
   on Main and an operator decides the fix.

Keep branches small and short-lived:

- Use a branch for ontology changes, app and pipeline work, corrections, and
  moderate data loads.
- Do not bulk-ingest or fully re-materialize a large table on a branch. Load
  it on Main, or in smaller batches merged one at a time. Branch data is
  written twice, once on the branch and again when Main takes it over, and
  merges of very large branches are slow.
- If the branch runs identity resolution, merge before Main resolves again. If
  Main resolves first, readiness fails until resolution is run again on the
  branch.
- Commit before the merge and merge often.

## Failure handling

- `401`: missing, expired, or revoked key.
- `402`: billing stopped the write. With `detail.code` `free_limit_reached`, a
  Free plan or Growth trial allowance is used up (`detail.resource` names it:
  `ai`, `compute`, `storage` and so on). Do not retry. Tell the person, and link
  `detail.billing_url` to upgrade, or for `ai` `detail.ai_settings_url` to save
  their own AI key. Reads and exports keep working.
- `403`: missing API scope, project role/capability, or policy approval.
- `404`: the record is outside the key's project/branch visibility or absent.
- `409`: active-run conflict, invalid state transition, or stale app revision.
- `422`: invalid request or an invalid resolution contract.
- `429`: key rate limit exceeded; honor `Retry-After`.
- `503`: the request ran out of its time budget, or the server was briefly
  unable to take it. See the limits below before retrying a write.

### Time limits and safe retries

| Limit | Value | What happens |
|---|---|---|
| Inline action function | 45 s wall time, 30 s CPU (plus 16 s of each per MB of input) | The run fails with a message naming the limit; worker-backed rules can raise it to 420 s with `adapter_config.max_runtime_seconds` |
| Request database budget | 55 s per request | Running statements are cancelled, the transaction rolls back, and the answer is `503` with `Retry-After: 5` |
| Gateway | 60 s | nginx answers `504` |

A caller that disconnects has its request's database work cancelled and rolled
back, over HTTP and over MCP alike. Executing an operation run is the
exception: once execution starts it runs to its recorded outcome even if the
caller leaves, so the outcome is never half-written.

Set client timeouts above 60 s so you hear the server's answer instead of
abandoning a request it is still running. The TypeScript and Python SDKs
default to 65 s. Retry reads, `429` (sent before any work runs), and `503` on
reads with bounded backoff honoring `Retry-After`. A `503` or a timeout on a
write may follow committed work: retry a write only when it is idempotent by
construction (an entity create with `identifiers`, `create_relationship`,
time-series observations with `idempotency_key`, a pipeline trigger with
`event_id`, an operation run with `Idempotency-Key`), and otherwise read the
current state before deciding.
The SDKs retry a `503` only for reads and keyed writes. Surface policy,
validation, and conflict responses to the operator with the response body
intact.

Persist the project ID, branch ID, Lodge run IDs, source asset IDs, and the
agent's last completed step. Do not persist API keys in logs, prompts, generated
code, App Workspace source, or Lodge entity properties.

Use `/api/public-openapi.json` and `/api/public-docs` as the customer contract.
The complete internal schema may contain operator and browser routes that API
keys cannot use and must not be used to generate customer clients.
