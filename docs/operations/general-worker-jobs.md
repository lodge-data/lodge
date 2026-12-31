# General worker execution and cost

The production general lane uses `lodge-general-jobs` for `asset_graph`,
`background`, `connectors`, `modeling`, `ontology_extraction`, and
`ontology_facets`. Each execution runs eight actor threads with the existing
middleware, scope, retries, cancellation, metering, and acknowledgment, on
4 CPUs and 8 GiB with a declared database budget of 35 connections. Azure
starts up to five executions at once, so the lane runs up to forty deliveries
concurrently. Summary refreshes run on a separate single-thread standing worker,
which bounds their database concurrency independently of general-job demand.
During a release, an old and a new summary worker may briefly overlap while
in-flight work drains, so at most `LODGE_ONTOLOGY_SUMMARY_REFRESH_SLOTS`
(default 2) refreshes run at once across every consumer and execution. A
refresh that finds every slot busy releases its delivery without failing; the
shape stays due and the next one-minute sweep queues it again. Each background
refresh runs its cohort aggregation queries one at a time and ends its read
transaction before publishing. Refreshes also enforce
`LODGE_ONTOLOGY_SUMMARY_PROJECTION_MAX_SOURCES` before aggregation.

Property-facet refreshes use a 25-second pacing budget and schedule a
continuation 20 seconds after yielding, before the worker's 30-second idle
timeout. Committed chunk cursors are resumed,
and incomplete facet values are not published. An additional chunk, a blocking
statement, or cleanup can extend a pass beyond the budget. Their separate
`ontology_facets` queue keeps those passes off the standing summary consumer.

## Where each queue runs

Production pins every consumer's queue list in the release configuration, and
`backend/tests/unit/admin/test_worker_queue_placement.py` checks each registered
queue's consumers. Each queue has one owner, except that an always-ready app
may share its queues with the one Job it fronts (`burst_lane` in the topology).

| Consumer | Queues | Why there |
| --- | --- | --- |
| `lodge-general-jobs` | `asset_graph`, `background`, `connectors`, `modeling`, `ontology_extraction`, `ontology_facets` | Burst ACA Job (`maxExecutions=4`, `activationListLength=8`) when backlog exceeds the standing VM `general-worker` |
| VM compose `general-worker` | `asset_graph`, `background`, `connectors`, `modeling`, `ontology_extraction`, `ontology_facets` | Standing 8-thread consumer on the VM absorbing steady work and `.DQ` retries without ACA cold starts |
| VM compose `summary-worker` | `ontology_summary` | Standing consumer on the VM bounding summary concurrency without Job startup latency |
| `lodge-materialization-jobs` | `tabular_materialization` | Its own 8 GiB memory admission and database write budget ([materialization-jobs.md](materialization-jobs.md)) |
| VM compose `resolution-worker` | `entity_resolution` | Standing consumer on the VM starting runs within a second |
| `lodge-resolution-jobs` | `entity_resolution` | One delivery per execution, run to completion; starts only for a run the warm worker is not already taking (at most one execution) |
| VM compose `worker` | `default`, `agent_goals`, `managed_pipelines`, `maintenance` | Need host resources the Jobs do not have (below) |
| VM compose `agent-worker` | `agent_tasks` | Hours-long agent loops on the host sandbox |
| VM compose `branch-worker` | `branch_runs`, `app_builds`, `quick_materialization` | Branch runs, readiness, app publication builds and short record loads a person waits on, started within the second |

The summary queue uses the shared tenant-fair admission policy. A summary
requested by a waiting user takes priority over eligible background refreshes;
if the same shape is already queued, one interactive delivery promotes it.
Running work is not interrupted, and a shared lease prevents duplicate builds.
The regular and system worker database pools limit new connections to ten
seconds. Summary refreshes retry database operational failures twice, after
30-60 and then 60-120 seconds, so a restarting database is not hit again at
once; other failures use the normal scheduled recovery. A shape whose refresh
failed is not queued again, by a read or the sweep, until its failure backoff
ends.
Summary consumers also run the broker's stale-reservation maintenance at most
once per queue every 15 seconds across the fleet. The broker's existing
heartbeat timeout and dead-letter retention remain unchanged; recovered
deliveries retain their original tenant and branch scope.

The VM queues stay because their actors reach host-local resources:

- `managed_pipelines`: the run advance executes Python transforms and function
  nodes inline through the authored-code sandbox socket, and ontology
  operations reach the function and agent-task adapters.
- `agent_goals`: full agent loops use the sandbox (`run_python`, shell), the UNO
  sidecar, and the agent session directory the API also reads.
- `maintenance`: `run_scheduled_task_on_worker` runs `backup_daily`, which
  writes to the backup volume.
- `default`: manual scheduled-task runs (which can name any task, including
  backups and transform dispatch), workspace text re-extraction through UNO,
  and the restore drills, which run operator shell commands on the host.

Actors on those queues without a host dependency moved to `background`:
library transfers, health compute, access aggregates, embedding
reconciliation, ground elevation, main compaction, model qualification,
datatable restores, artifact recovery, project deletion and tenant
reassignment, merge proposals, site-model validation, and space-time search.
Messages already queued under the old names still run on the VM, which can run
every actor.

Branch runs (stage, commit, merge, delete) and branch readiness refreshes run
on the VM's `branch_runs` queue, consumed only by the compose `branch-worker`.
They have no host dependency, but an operator waits on each one, and a
general execution can take a minute or more to start. On the always-on VM they start within the second. Their
own service keeps a merge that runs for hours from filling the main worker's
threads, and its drain lease holds only `branch-worker` on the previous
release during a deploy, never the pipeline advances.

App publication builds run on `app_builds`, on the same `branch-worker`. A
standing worker process runs one message per queue at a time
(`WORKER_QUEUE_PREFETCH` in `backend/worker_supervisor.py`), so on `connectors`
a build waited for whichever sync or upload was running, which can take hours.

Record loads expected to be short run on `quick_materialization`, on the same
`branch-worker`. A load qualifies when its table has at most
`LODGE_MATERIALIZATION_SMALL_RUN_ROWS` rows and the mapping's last completed
run took at most 30 seconds (`backend/modules/ontology/projection/quick_lane.py`).
The rest go to `lodge-materialization-jobs`, where a delivery can wait for a
container to start. In the two weeks to December 31, 2026, 86% of loads
qualified; the median load took about one second and had waited three minutes.

Small actors that fire every few minutes and finish in seconds stay on the VM:
read-cache refresh and access-governance drains on `maintenance`, audit event
delivery on `default`. On the general Job each would start an execution that
pays for startup and the idle exit to do seconds of work.

`docker-compose.external.yml` pins the VM worker's list on Azure consumption
hosts, so a `.env` value cannot move it onto a fleet queue.

## How an execution takes work

An execution holds at most one unacknowledged delivery per actor thread across
all six queues. Dramatiq's own prefetch is per queue, so without this cap an
idle-looking execution could hold up to six times its thread count; work it has
not started stays in Redis, where the scaler counts it and other executions can
take it.

Azure's scaler starts one general execution per eight ready messages on a
queue, the execution's thread count, beyond the executions already running. A
burst of a few messages starts one execution, not one each. An execution keeps
admitting while it
has work, for up to an hour, instead of closing after a fixed number of
deliveries: a closed execution still running one long delivery would count as
running while seven threads sat idle, and new work would wait behind it. A
failed delivery is recorded and makes the execution exit nonzero; it closes
admission only when nothing else is running, for the same reason.

Azure counts a draining execution as running even after it stops taking new
work. The scheduler checks the six ready queues every five seconds and, while
work is waiting, reads the configured Job's execution states using its existing
read-only Azure identity. Each general execution reports its available delivery
slots in a Redis key refreshed every second and expired after five seconds.
The scheduler subtracts those slots from the deliveries waiting across all
ready queues before it signals demand. A full worker therefore permits another
execution on the next check; a worker still starting is temporarily treated as having
free slots until it reports or its first minute passes. If a new worker never
reports, further scale-out may wait for that minute. The signal and the other
queue rules use the same per-execution thread count, and the Job's existing
execution ceiling still applies.
The signal contains no broker messages and expires after 30 seconds. The
ready queues are rechecked atomically before it is written. When the scheduler,
Redis, or Azure is unavailable, the signal expires and the original queue
rules remain active. The native delayed-queue rules remain in place: a running
worker re-enqueues a delayed message on its ready queue when it is due.
The periodic check can request an extra execution just as another worker takes
the message; the existing ceiling and idle timeout bound that extra capacity.

Template updates apply only to future executions. Each release writes its
commit onto the general Job's template as `LODGE_WORKER_RELEASE`, taken from
the image tag, because a release that retags an unchanged image keeps the
older commit baked in as `LODGE_GIT_SHA`. After every Job template carries a
release, the deployer publishes that commit
(`backend/core/ops/worker_release.py`); an execution whose template names
another release stops admitting, finishes what it holds, and exits. New work
goes to executions started from the current template, and an old execution
lasts only as long as the deliveries it already held. An absent or unreadable
marker never closes admission, and an execution whose template names no
release (an image tag that is not a full commit SHA) does not check it.

Executions exit after 30 seconds without work, on interruption, or when
admission has closed and their deliveries are finished. Interruption hands
unstarted deliveries back to Redis. The materialization and resolution lanes
keep their single-thread bounds: at most ten (resolution: one) work deliveries
within 300 seconds, and a failure ends admission. Refused deliveries keep their
separate 2,000-delivery bound in every lane. The 90,600-second execution
ceiling accommodates the existing long actor deadlines. Redis scalers watch
both ready queues and `.DQ` delayed queues, so retries still wake a worker when
no fresh messages arrive. The standing summary worker continuously consumes its
own ready and delayed queues.

Coalesced asset-graph reruns wake the worker only after their queued state commits.
Cancelled work is not promoted; each promoted rerun has its own retry budget.
Card preparation uses this path for partial passes that published cards, so a
long periodic task cannot strand the next pass. A pass that yields without
publishing work schedules a delayed drain after one minute and retains that
retry time in the queued execution. Immediate and delayed wakes are kept
independently, so foreground work cannot consume a future retry's notification.

## Capacity and cost

The fleet's connections must fit your PostgreSQL server:

```text
sum over Jobs (connection budget x execution ceiling)
  + peak connections from the API and the standing workers
  <= max_connections - superuser_reserved_connections
```

A Job's connection budget is its `LODGE_WORKER_DATABASE_CONNECTION_BUDGET`, and
its execution ceiling is the Job's maximum executions. For example, a Job with a
budget of 20 and a ceiling of 3 can hold 60 connections. Read the peak from
`active_connections` over a busy period, and check the database's I/O use too,
before you raise a ceiling. Concurrency beyond what fits needs connection
pooling in front of PostgreSQL, not larger numbers here.

Give each execution enough memory for its largest deliveries running together:
an out-of-memory kill takes every thread's delivery. The general Job is
allocated 8 GiB.
Executions bill per active vCPU-second and GiB-second, shared by the lane's eight
threads, and nothing while the queues are empty. Compare Azure
execution durations and billed compute before and after a topology change,
rather than interpreting low CPU as proof of idle work.

## Fair turns across tenants

Every tenant's work shares the `connectors`, `managed_pipelines` and
`asset_graph` queues. Taken first in, first out, a tenant that queues the most
holds every slot: one tenant's timer-started pipelines could overlap constantly while
another tenant's manual sync waited behind them.

All three queues now take turns with the materialization Job's ordering
(`backend/core/runtime/fair_turns.py`, see `docs/operations/materialization-jobs.md`):

- Work a person started goes first. Every HTTP request marks the messages it
  enqueues as interactive for one hour, and a worker carries the mark onto the
  follow-up messages of the same chain (the next pipeline advance, the
  connector sync a pipeline step starts). Timers, sensors and sweeps enqueue
  background work. Asset-graph rows whose `source` begins with `manual` are
  interactive.
- Interactive work goes first only while its tenant holds no more than an even
  share of the running slots among the tenants competing for them (those with
  work waiting plus those already running). Over its share, its interactive
  work is dealt as background, so a tenant that scripts API calls cannot push
  other tenants' timers back. A stamp that is not a finite epoch second is
  ignored.
- Within a class, the tenant holding the fewest running slots goes next, then
  the one served least recently. With nobody else waiting, one tenant may use
  every slot.

For `connectors` and `managed_pipelines`, a delivery that another waiting
message is owed is re-offered at the back of its queue and skipped before
metering (`backend/workers/fair_admission.py`). It is a no-op delivery for the
general Job, like a refused claim. Running slots are counted per queue in Redis
(`<namespace>:fair:<queue>:running`), renewed every 30 seconds and lapsing 90
seconds after a worker dies. The comparison reads the first 200 ready messages
and is reused for one second. A message owed the turn stops holding it after 30
seconds as one worker sees it, so a delivery no consumer can take (a rollout
pause) never stalls the queue. Any failure to read Redis admits the delivery
in broker order.

For `asset_graph`, the drain picks its rows from five times as many due rows in
turn order, and between rows it gives the slot up, with a fresh drain message,
when another tenant's row is owed it.

## Cutover and release

The existing `LODGE` production deployment has already cut over to
`lodge-general-jobs`. The one-time app-retirement procedure below applies
only to an installation that still runs the former worker Container App.
Check its live resources before repeating any cutover step.

Use `materialization-job.bicep` with `lane=general`, the existing general
worker's secure environment, secret mounts, managed identity, and Redis rules.
The production `worker.bicep` declares the Job and its VM-scoped release role.
Verify the runner against an isolated Redis namespace before production.

Pause `lodge-batch-workers` admission and wait for its admitted deliveries to
finish before creating the production Job. Do not terminate an active actor.
After deployment, a maintainer script verifies the Job
through the production VM's managed identity, deactivates the drained app's
revisions, confirms none remain active, and atomically persists
`LODGE_GENERAL_WORKERS_JOB=lodge-general-jobs` in the deployer's environment.
The helper is called under the deployment coordinator's admission fence.

Future releases patch each Job's template, Codex login, execution ceiling and
queue rules without stopping active executions. A rule or ceiling change resends the
Job's existing secrets from `listSecrets`, so every Job's release role includes
that action. The general Job uses the independent `lodge-general-job` fence.
The app rollout path remains available for installations that have not cut
over; with the Job selected it never inspects, rolls, or restores the old app,
including when another lane's release fails.

For rollback, pause `lodge-general-job` admission and wait for its execution
to finish. Disable its event triggers before clearing the deployer's Job
selection and restoring the prior app revision with the normal app rollout
helper. Never enable both consumers. Preserve queued and delayed messages.

Summary warmup refreshes views read within `LODGE_ONTOLOGY_SUMMARY_WARM_IDLE_DAYS` (default one day). Older views retain their durable snapshots and refresh when read again; background deliveries that became idle while queued are released without rebuilding. A concurrent read retains or re-enqueues its refresh atomically, and interactive deliveries are never skipped for idleness. Snapshot collection remains governed separately by `LODGE_ONTOLOGY_SUMMARY_IDLE_SHAPE_DAYS`.
