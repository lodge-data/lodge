# Zero-impact production releases

Lodge production separates release construction from release activation. The
dedicated self-hosted runner labeled `lodge-release` builds and scans immutable
images; the production VM only pulls a complete release and switches traffic
after the candidate API has proved ready. This keeps compilers, BuildKit, and
image-layer writes off the latency-sensitive host.

This page describes how Lodge's own hosted service is released. It is not a
self-hosting guide: a self-hosted installation upgrades with the steps in
[deploying.md](deploying.md#upgrades), which restart the API briefly.

## Release contract

`.github/workflows/production-release.yml` runs for each commit merged to
`main`. It authenticates to Azure with GitHub OIDC and plans, builds, scans, and
publishes releases on the dedicated `lodge-release` runner. Images whose inputs
did not change since the previous complete release are retagged at the same
digest; changed images are rebuilt. The app IDE inputs include both
`docker/app-ide/` and `backend/app_ide_runtime/`, which is copied into that
image; gateway or runtime source changes therefore rebuild the IDE image:

The frontend build pins npm 10.9.2 before `npm ci`. The lockfile contains
vendored file overrides that npm 11.12.1 rejects during a clean install; rebuilding
from an empty dependency cache must use the pinned installer.

Each build creates its own Buildx builder without changing the shared default.
Build actions receive that builder's name explicitly; the candidate CLI receives
it through `BUILDX_BUILDER`. This prevents parallel jobs on the runner from
using a builder that another job removes during cleanup.

When rebuilding nginx, BuildKit bypasses the `nginx` stage cache so Alpine
security updates are fetched again even if the base-image digest is unchanged.
Other image stages retain their registry-backed caches. The resulting nginx
image must still pass the fixable high/critical vulnerability scan.

The merged-PR authorization step retries the GitHub commit-to-pull-request
lookup for up to 25 seconds. GitHub can briefly return no associated pull
request immediately after the merge-triggered push; this bounded retry keeps
the merge-only release rule without rejecting valid merges during that
consistency window.

- backend, including the matching frontend bundle
- nginx runtime
- model serving, including M2 and M3 runtimes
- app IDE
- realtime collaboration
- sandbox runner
- snapshotter
- UNO

Each image is tagged with the full 40-character Git commit SHA. A fixable high
or critical vulnerability fails the scan of the pushed candidate. The workflow
publishes `lodge-release:<sha>` only after every image has passed and reached
ACR. Production treats that marker as the release transaction boundary: no
marker means no pull and no activation. The release being published plus the
nine newest earlier complete releases are retained. Cleanup removes only
expired SHA tags, never a shared image manifest, so identical image content
cannot cause a retained release tag to be removed. Retention and the untagged
manifest purge run before the marker exists. The marker is published only after
every image tag of the release is re-read and still points at the digest it had
before cleanup. A tag lost during cleanup fails the run without a marker, and
production keeps its current release instead of retrying a pull that cannot
succeed.

The production VM uses its managed identity for pull-only ACR access. The
workflow uses a separate federated identity with push and delete access on the
registry for release publication and tag retention. There is no ACR password
or Azure client secret on GitHub or the VM.

The production root filesystem disables synchronous discard. The weekly
`fstrim.timer` remains enabled, so block reclamation happens as maintenance
instead of turning Docker layer removal into sustained request-path I/O wait.

## Confirming a frontend release

A partial deploy can advance `/var/lib/lodge-deployed-sha` while leased work
keeps API containers on an earlier image. Frontend synchronization runs with
the API cutover, so that marker and a green health smoke do not prove a UI
change is live. Before a frontend release is reported as live, a verifier on
the VM compares the frontend entry point served through nginx with the
entry point inside the requested immutable image. It fails on an old bundle,
image-read failure, or HTTP failure. It does not replace functional browser
verification or prove that held API services have converged.

## Activation order

The two-minute deploy loop compares `origin/main` with
`/var/lib/lodge-deployed-sha`. In registry mode it checks at most the newest 32
first-parent Main commits for a complete release newer than the deployed SHA.
Each marker lookup has a 15-second bound. A moving Main head does not invalidate
an already complete ancestor release. The selector rejects divergent history or
rollback, and skips older releases without the pinned-release protocol. If none
qualifies, the live release stays in place until a subsequent loop.

The selected commit is checked out cleanly and its own deploy script is
re-executed under the retained deployment lock. All helpers, Compose files,
migrations and images therefore come from that same revision; newer configuration
is never paired with older images. The next loop fetches Main again.

Before convergence and again before each API candidate starts, the deployer
requires at least 4 GiB of host `MemAvailable` and checks that every replica in
the active nginx route is healthy and ready. If memory or a serving replica
fails the check, it logs the reason and defers staging without switching the
route. A first installation with no existing API containers can bootstrap.

The edge does not replay a request after an upstream connection fails. A
request interrupted by a replica failure can receive a 502; this prevents
the same expensive read from exhausting the remaining replicas in turn.

On the Azure consumption host, the application containers share the
`lodge-runtime.slice` cgroup, limited to 65% of host memory with no swap. The
remaining memory is available to the host, monitoring, Docker, SSH, and nginx.
Each API replica is limited to 2 GiB and each sandbox runner to 3 GiB, with
no additional swap; the worker retains its 4 GiB ceiling. A container can be
killed and restarted when its limit or the shared limit is reached.
The deploy gate checks each container's own memory limit and accepts the
slice's zero swap limit for swap. Docker writes a container's swap limit
straight to its cgroup, and any systemd reload (package upgrades, the Azure
run-command agent) resets it to `max`. The slice unit's limit survives the
reload and still blocks swap for every container in it.

The first rollout into the slice waits for leased work still running outside
it. After the new API generation passes health and public smoke checks, the
deployer stops the old uncontained generation only when its incoming
connections and work leases have cleared. If they have not cleared, the new
route stays active and the deploy waits to reuse the old slot. That transition
does not retain a rollback slot. If the host cannot enforce the slice and
container limits, the deployer defers instead of declaring the rollout complete.

After every cutover inside the slice, the previous blue/green generation is
stopped, not kept running. Its containers stay on the box for rollback, which
starts them again and waits for readiness before switching the route. A running
standby doubled API memory inside the 65% slice, which can hold the slice at its
limit until the services evict each other's code pages and the API stops
answering. Each deploy tick also stops an inactive slot that is
running for any other reason. The deployer first waits up to
`PARK_QUIET_SECONDS` (300) for the slot's open requests and work leases to
clear, then stops it with the normal 120 s graceful drain.

Host `MemAvailable` cannot see the slice's own limit, so candidate staging
also checks the slice: the candidates are staged only when the slice's
anonymous memory, plus 1 GiB per candidate (`API_STAGING_REPLICA_KB`), plus a
1.5 GiB file working-set reserve (`API_STAGING_FILE_RESERVE_KB`), fits under
`memory.max`. Otherwise the deploy defers with a `runtime slice needs` log line
and the serving route is unchanged. A deploy that keeps deferring for this
reason means the box needs fewer API replicas (`LODGE_API_REPLICAS`) or more
memory.

For a new release the deployer:

1. selects the reviewed release checkout and validates runtime configuration;
2. verifies the complete-release marker and pulls every exact-SHA image at low
   CPU and I/O priority;
3. waits for active agent runs and worker-backed jobs to drain;
4. runs forward-compatible database migrations;
5. health-gates changed background services and rolls the sandbox runner;
6. starts a full inactive API generation with no public route or shared
   service alias;
7. checks every candidate's `/healthz/ready` endpoint throughout a soak;
8. atomically replaces nginx's runtime upstream file with candidate individual
   container DNS names and sends nginx a graceful reload;
9. syncs the matching frontend, with `index.html` written last;
10. verifies public behavior through the real TLS/server-name path;
11. records the active slot and deployed SHA only after every gate passes.

The nginx configuration is live before the frontend it ships with: nginx reads
it from the release checkout, the edge check before step 6 reloads it, and the
frontend follows in step 9. Anything the edge pins about a frontend file must
therefore hold for the previous file too. The app preview host's inline script
is the one such pin. `app-server.conf` allows the new script's hash, and each
frontend sync records the hashes of the hosts it has served in
`.app-preview-hashes.conf` in the frontend volume, which `nginx.conf` includes.
Any reload, restart, failed cutover or slot rollback then allows the host that
is actually in the volume. The post-deploy smoke compares the served script
with the served policy and fails the deploy when a browser would block it:

```bash
scripts/security/app_preview_csp_check.py lodgeplatform.com
```

Run it on the app host; it reads the edge over loopback.

Migrations marked `requires_runtime_convergence` activate through a separate
step. The pre-cutover command, `python -m backend.scripts.ops.migrate_release
prepare`, stops before the first pending activation revision. Production API
startup follows the same preparation boundary. Compatible columns, functions,
backfills and concurrent indexes can therefore finish while the prior runtime
continues serving.

For access retirement, the compatible chain prepares through revision `0747`,
including Library clearances, profile edits, audited admin exports, viewer
analytics, authenticated pipeline and model input receipts, serving admissions,
current-reader SQL and binary graph access, and checked model history promotion. The eleven legacy access tables remain
available throughout preparation. Revision `0709` is the final activation step;
it verifies complete retained source evidence before removing those tables.
Revision numbers therefore do not imply execution order.

After API cutover and worker convergence, the deployer runs `python -m
backend.scripts.ops.migrate_release activate` and repeats the public smoke. Held
services defer activation. Managed batch workers must have verified release
templates, and every unfinished Job execution must use that release; updating
a Job template does not change its existing executions. Execution checks follow
all pages and reject incomplete responses. See the
[Azure execution API](https://learn.microsoft.com/en-us/rest/api/resource-manager/containerapps/jobs-executions/list?view=rest-resource-manager-containerapps-2025-01-01).

Pending activation also requires positive API generation verification. Every
running container with the exact Compose project and `api` service labels must
use the expected release image ID, including warm blue/green slots and legacy
replicas. The selected active API must belong to that verified running set.
Registry releases resolve the deployed commit's backend image; local builds use
the effective Compose API image. Both require its OCI revision label to match
the deployed commit. Missing metadata, an empty or changing inventory, and old
images keep activation pending with concrete container identities in the log.

This check never stops, removes or restarts a container. Before activation, an
operator must verify current work and healthy persistence, then retire exact
obsolete API generations through normal TERM with unbounded grace, preserving
their containers and images for audit and schema-compatible recovery. Detached
turns may be interrupted and use normal saved-context recovery; empty leases do
not prove completion or lossless context persistence. A hung stop defers
activation rather than escalating to a hard kill. Retention does not authorize
restoring a pre-custody runtime over protected history. Ordinary
releases without a pending activation revision retain the stopped rollback slot.
Run `scripts/smoke/test-schema-api-generation-docker.sh` with an available Docker
daemon to exercise the gate. It creates uniquely named disposable resources
from a cached `redis:alpine` image without network access, published ports or
GPUs and removes only those resources.

The ordinary deploy loop retries deferred activation. The runtime SHA alone
does not prove enforcement is active: `python -m
backend.scripts.ops.migrate_release pending` must return `ready`. Do not run an
activation directly until all serving APIs and background consumers support it.

Custody preparation also excludes durable native model admission metadata from
signed administrative message exports. This privacy mask remains after a schema
downgrade because the saved admissions still exist. The export receiver retains
its identity, owner, permissions and unrelated output fields; its deliberate
mask change means the downgraded function catalog is not byte-identical to 0754.

Preparation also installs the project Studio reference and history readers and
owner-only presentation preferences. These compatible definitions and saved
preferences remain after downgrade; a repeat upgrade validates their reviewed
shape and security before reuse. They do not publish or rewrite legacy workspaces.

Nginx keeps established connections on old workers during a graceful reload.
New connections use the selected generation. The old named API generation
stays running, without receiving traffic, until it is reused by the following
release. Docker DNS refreshes these explicit replica names after host restarts
or address reassignment; the shared `api` alias never selects a candidate.

## Failure behavior

Ordinary migration statements have a 250 ms lock-acquisition limit. A queued
exclusive DDL lock can block later worker progress updates even while the
migration itself is waiting. The migration must yield well before workers'
five-second progress deadlines; it rolls back and the normal deploy loop retries
after the conflicting transaction drains. Do not raise worker timeouts or stop
their transactions to force deployment. Concurrent index operations retain their
separate migration timeout policy. This bounds lock acquisition, not the time a
successfully acquired DDL lock is held; migrations still require online-safe design.

The marking conversions in revisions 0703 and 0704 prepare schema and functions
in one transaction and record one private preparation marker. Public-table
alterations, foreign keys to live parent tables, and trigger replacements each
run in their own short, lock-retried transaction. A later blocked install does
not retain an earlier table’s lock. Capture triggers finish before conversion;
the conversion and Alembic version commit together. Retrying an interrupted
revision resumes the prepared schema and repeats only idempotent installs,
then reruns any uncommitted conversion. Keep the preparation markers until both
revisions have committed; do not manually stamp past a failed conversion.

A candidate that fails startup, readiness, or soak is removed before nginx can
route to it. A route, frontend-sync, or public-smoke failure restores both the
previous per-container DNS upstream and the previous frontend bundle. The failed SHA
is not recorded, so the deploy loop retries after the underlying release is
corrected.

A failed candidate also rolls the background services back to the previous
images. A route switch that fails before the candidate served (capturing the
serving route, or writing or reloading nginx) leaves them on the new release:
they passed their health checks, and rolling them back would only converge
them again on every retry. The serving route lists only the running
containers of the active slot; a stopped replica left by an earlier, larger
replica count is ignored and removed when that slot is next reused.

The initial transition from legacy Compose replicas captures their individual
container names before the candidate route is written. Rollback therefore cannot resolve
through the shared `api` DNS name and accidentally include a candidate.

Background-service images are snapshotted before convergence and restored if a
later API cutover fails. Queued work remains durable in Redis while workers
drain or restart.

## Operator controls

If GitHub does not create the normal push-triggered release run, dispatch the
same workflow against the reviewed `main` commit:

```bash
gh workflow run production-release.yml --ref main
```

The workflow's authorization job still rejects any selected commit that is not
the merge commit of a pull request into `main`. A manual dispatch changes only
how the release starts; image scanning, the complete-release marker, and the
production activation gates remain identical.

Inspect the selected generation and its first container:

```bash
sudo /opt/lodge/scripts/deploy/api-slot.sh status
```

Run a command in the active API generation:

```bash
sudo /opt/lodge/scripts/deploy/api-slot.sh exec -- python -m backend.scripts.example
```

Switch back to the previous (stopped) API generation and its matching frontend.
Rollback starts it, waits for readiness, switches the route, then stops the
generation it left:

```bash
sudo /opt/lodge/scripts/deploy/api-slot.sh rollback
```

## Benchmark and emergency backend candidates

Use the manual `Backend candidate image` workflow for `main` or the exact head
of an approved pull request that needs an image before merge. It builds only the
`backend` target, reuses the registry-backed BuildKit cache, verifies the
published image's revision label and uvicorn command, and runs the same blocking
Trivy policy as a production release. It does not publish a `lodge-release`
marker and therefore cannot activate itself in production.

The same path can be run from a machine with Docker Buildx and Azure access:

```bash
make backend-candidate REGISTRY=yourregistry.azurecr.io
```

The tag is always the full committed Git SHA. Existing tags are read back and
accepted only when their backend image contract matches; a tag that resolves to
nginx or another target is rejected instead of overwritten. The context is
created from committed Git objects and the root Dockerfile's dedicated ignore
file admits only its backend/frontend and shared TypeScript SDK source inputs, excluding tests, local
dependencies, generated output, caches, and unrelated repository content.
The frontend stage preserves the repository's sibling `frontend/` and
`sdks/typescript/src/` layout so shared SDK imports resolve inside Docker.
SDK source changes also invalidate the backend release plan; they must not
reuse an image built from an older SDK.

Rollback takes the same deployment lock, verifies every target replica before
the switch, gracefully reloads nginx, restores the target frontend, and runs
the public smoke suite. If verification fails, it restores the generation that
was active when rollback began.

Database migrations must remain expand/contract compatible because both API
generations share one schema. Add nullable structures first, deploy compatible
read/write code, backfill, and remove old structures in a later release.

### Compact tabular relationship ledger rollout

`LODGE_TABULAR_RELATIONSHIP_LEDGER_MODE` is an expand/contract switch for
row-backed tabular relationship evidence. Its default is `legacy`; do not set
it during the reader release that first creates
`tabular_relationship_assertions` and the union evidence view.

Roll it out in this order:

1. deploy the additive reader release with every read, audit, purge, recovery,
   and branch-promotion path aware of both ledgers, while all writers remain
   `legacy`;
2. after every live and warm revision contains those readers, set writers to
   `dual`, verify logical evidence counts remain deduplicated, and retain that
   mode for the full old-revision rollback window;
3. set writers to `compact` only after no rollback target is blind to compact
   assertions and mixed-version recovery, purge, and branch operations have
   passed production smoke;
4. retire generic row-backed contributions only after all pre-switch runs have
   completed or been rerun successfully in compact mode.

Changing directly from `legacy` to `compact` is not rollback-safe: an older
worker cannot see compact evidence and may delete a still-supported canonical
relationship. The migration deliberately performs no blocking backfill;
existing generic evidence remains authoritative until a compact rerun replaces
it. Migration 0506 also refuses to downgrade while any compact assertion lacks
an active generic twin; restore `dual` evidence first rather than silently
discarding compact-only provenance.

## Routing and monitoring

`nginx/runtime/api-upstream.conf` is the only customer-traffic selector. Named
slot containers do not own the `api` alias on the request network. Public API
traffic and realtime's internal authentication call traverse nginx's selected
upstream.

Prometheus joins a separate private `lodge_metrics` network. After public smoke
passes, every active replica joins that network under the `api` alias and the
warm generation disconnects. The `lodge-api` job requests `/metrics?scope=process`
from each discovered address, preserving independent request counters. Only the
first active replica owns `api-database-metrics`; the `lodge-database` job requests
`/metrics?scope=database` through that alias once. Database-backed collectors
retain their complete samples without multiplying shared run telemetry by the
replica count. Cutover and rollback reconcile both aliases. The unqualified
`/metrics` endpoint continues to return both scopes for existing consumers.
Collection runs in a worker thread so a slow scrape cannot occupy the API event
loop; collector registration does not query the database during startup.

The separate monitoring Compose project budgets Prometheus to a 2560 MiB Go
memory target and a 4 GiB container limit without additional swap. Its existing
14-day/4 GB retention and persistent volume remain intact. App deployment does
not converge this project, so its configuration changes are applied separately. Check all `lodge-api` targets and the singleton
`lodge-database` target are up, inspect `/api/v1/status/runtimeinfo` for the Go
memory limit, and check host memory/I/O pressure and real API latency under
scrape load. `LodgeDatabaseMetricsDown` alerts if shared telemetry is unavailable
for five minutes.

The nginx container mounts its configuration and runtime upstream from the
host. Ordinary app and nginx-configuration releases use `nginx -t` followed by
a graceful reload; they do not recreate the edge container. The first release
that adopts this architecture performs one health-gated nginx bootstrap from
the historical baked configuration.

## Graceful shutdown and drain gates

The Compose topology gives API requests 120 seconds, workers 300 seconds, and
scheduler/realtime processes 60 seconds to finish after SIGTERM. Uvicorn runs
one process per API replica; a multi-worker supervisor can leave a listening
socket bound while its children drain, causing requests to hang instead of
failing over.

The Lodge worker entrypoint is PID 1 and runs Dramatiq in an isolated process
group. It forwards TERM and INT to that exact group, maps HUP to a controlled
shutdown rather than an unsupported reload, and allows 60 seconds
for actor interruption handoff, then kills only descendants that exceeded the
bound. A lifecycle pipe identifies each booted Dramatiq WorkerProcess; failure
to report within that same bound or a subsequent process exit tears down a
launcher blocked behind an auxiliary Prometheus fork. This is process-liveness
reporting, while the existing worker-ready log remains the readiness signal. A
stopped actor process cannot leave metrics holding the old Container Apps
replica and its dedicated-node resources for the platform's full five-minute
grace period.

Before migration or convergence, the deploy loop checks Redis for
`run:active:*` agent turns and `job:active:*` worker-backed jobs. A restart
kills only the container it replaces, so a lease holds back only the service
running it:

- job leases and `run:active:*` agent turns record their holder's hostname,
  which the deployer maps to an on-box Compose service. Work on the active API
  slot holds nothing, because the cutover replaces only the inactive slot;
- a lease held by a batch-fleet replica does not hold the box, and a lease held
  on the box does not hold the fleet rollout;
- every service that is not held, the migrations and the API cutover proceed
  immediately. The release is recorded with the held services listed in
  `/var/lib/lodge-drain-held-services`, and each later deploy tick converges
  them once their leases clear;
- a lease without a holder, published by an image from before attribution,
  still holds the whole deploy for up to 15 minutes per tick;
- the deployer re-scans leases immediately before converging background
  services and again before rolling them back after a failed API cutover or
  smoke check. Work that started after the first scan (a scheduled task firing
  during the migrations or the cutover) holds its service the same way, and a
  held service is left on the new release rather than rolled back. If that
  re-scan cannot verify the leases, the rollback is skipped and the next tick
  retries the deploy.

Every scheduled task run holds a `job:active:scheduled-task:*` lease naming
its container: the scheduler for cron runs, the worker for manual runs from
the admin page. The lease stops renewing once the run exceeds the task's
running window (`running_timeout`, 30 minutes by default; `backup_daily` uses
`backup_timeout_seconds` plus 15 minutes, 75 minutes by default), so a wedged
task releases its service within 90 seconds of that window. A run killed
anyway leaves its state row `running`; the scheduler marks such a row
`failure` (`cancelled` if a cancel was pending) and raises the task failure
alert once the row has shown no progress for its running window.

Held services therefore run the previous release against the migrated schema.
That is the existing expand/contract contract for the warm API generation and
the batch fleet; migrations also cap lock waits, so one blocked by live work
fails and retries on the next tick instead of queueing other queries.

Waiting is bounded by how long the box has been partially deployed, recorded in
`/var/lib/lodge-drain-deferred-since` and cleared when nothing is held:

| Partial for | Effect |
| --- | --- |
| under 60 minutes | every lease holds its service |
| 60 minutes | leases marked `resume=handoff` stop holding; SIGTERM hands those runs back to the queue |
| 24 hours | no lease holds; no leased run kind may run longer (materialization and property-index runs declare `max_duration` 24 hours), so this interrupts only work admitted after the deferral began |

The deploy log names each held service and every lease a ceiling overrides.
Only an actor declared with `notify_shutdown` whose interruption returns the
run to the queue with its attempt refunded and completed phases retained may
hold a resumable lease. Project branch stage, unstage, commit, merge, and
delete runs qualify: staging keeps completed batches, promotion is one
transaction, and cleanup after promotion resumes by phase. They hold a
`job:active:project-branch:*` lease through execution and terminalization;
unclaimed duplicate deliveries do not hold the deployment gate.

Managed pipeline advances (`job:active:managed-pipeline:*`) also qualify. The
worker's advance commits after every step it dispatches, so a finished step is
durable before the next starts. On SIGTERM the interrupted inline step (a
transform) returns to `pending` with its attempt refunded and a fresh advance
is offered; the next worker dispatches only the steps not done. Steps waiting
on work elsewhere (a connector sync, a table build, an agent run) keep
running and are reconciled by the next advance. Before raising `Shutdown`,
the worker records each run it is advancing in Redis
(`lodge:pipeline_run_handoff:<run_id>`, 24 hours). A statement that outlasts
the shutdown grace is SIGKILLed and no handoff runs; the marker tells the next
advance to refund that step instead of charging it. A worker that dies on its
own leaves no marker and the step is charged as before.

Asset-graph executions (`job:active:asset-graph:*`) qualify when every asset
they compute declares `resumable=True`: its compute commits in units and skips
units already done. Card preparation (`entity_brief_refresh`) commits batch by
batch and builds only missing or stale cards. On SIGTERM such an execution
returns to `queued` with its attempt refunded and a drain message offered.
Other asset-graph executions, such as projection rebuilds that pass upstream
results in memory, replay from the start and keep a non-resumable lease.

Worker-backed operations that run an agent task hold no drain lease. A
deploy interrupts them: the worker raises `Shutdown` in the agent's thread
(or SIGKILLs it after the shutdown bound), and the outcome depends on the
change ledger on the execution's checkpoint, which records every gated call
the agent is allowed to make before it runs. An attempt whose agent changed
nothing returns to the queue with its attempt refunded and starts a fresh
agent, up to three claims. An attempt whose agent made a change, or one
claimed before the ledger existed, fails with a reason naming the changes
and telling the operator to propose the operation again; it is never
restarted automatically. The operation's own effects are applied only in the
transaction that ends the run, so an interrupted attempt never applied them.

A failed Redis lookup, or a holder that cannot be mapped to containers, defers
the deploy; neither is permission to interrupt customer work. The isolated
worker rollout defers on busy fleet leases or lookup failure and releases its
admission pause so queued work can continue.

The gate does not establish
revision-specific draining or guarantee survival of platform scale-in, OOM,
lost leases, or a deployment that bypasses the gate. Worker-backed operations must
retain persisted status, progress, cancellation, and idempotent recovery; the
deploy drain is not a substitute for those contracts.

## Explicit limits

- The first adoption release replaces the historical nginx container once to
  install the stable bind-mounted configuration. Continuous external probes
  are required during that controlled bootstrap.
- Worker, scheduler, realtime, UNO, Collabora, and app-IDE processes remain
  single generation. They drain and restart only when their image content
  changes. This does not consume API request capacity; realtime and document
  clients may reconnect.
- Applying a new nginx base-image security update or changing the nginx
  service definition (for example its `logging` block) requires a controlled
  edge replacement with `scripts/nginx/nginx-replace.sh`, which briefly refuses new
  connections and drops open websockets. Configuration-only changes do not.
- A destructive database migration can invalidate the warm generation, and a
  drained worker keeps running the previous release against the migrated
  schema. `backend/tests/unit/admin/test_migration_backward_compatibility.py` blocks
  new unreviewed contractions in any `upgrade()`: alembic `op.drop_*` and
  rename helpers, and `DROP FUNCTION`/`TABLE`/`VIEW`/`TYPE`, `DROP COLUMN`,
  `DROP ATTRIBUTE` and renames issued through `op.execute` strings, helper
  modules or the `backend/migrations/sql` files a migration loads. To remove a
  function, keep a no-op shim for one release and drop it in a later
  migration. Record a reviewed contraction in
  `backend/tests/support/migration_contraction_reviews.py` with the release
  that removed its last caller. Authors remain responsible for the
  expand/contract sequence.

Frontend compilation is cached by frontend source, shared TypeScript SDK source,
lockfile and build arguments. A backend-only revision does not force a frontend
rebuild. The final backend image still records the exact release SHA in
`LODGE_GIT_SHA` and its OCI revision label; local Git metadata is excluded from
the Docker context.

Self-hosted image scans install the pinned Trivy binary under the job temporary
directory before running the blocking vulnerability scan. Parallel runners sharing
a Unix home directory must not install into the same user-wide binary path.

Release and candidate jobs also keep Azure CLI accounts and Docker credentials
under their job temporary directory. One job logging out must not clear another
job’s cloud credentials, registry authentication or Buildx configuration.
