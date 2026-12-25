# Deployment resource accounting

Customer allowances cover resource consumption. Seat counts and project counts are separate existing entitlements; they do not measure infrastructure consumption.

## Cost inventory

| Cost driver | Measurement needed | Control boundary |
| --- | --- | --- |
| SDK and application API traffic | Authenticated requests, complete response bytes, concurrent requests | Request admission and ingress capacity |
| Materialization, ingestion, connectors, exports and scheduled jobs | Attempts, elapsed milliseconds, CPU milliseconds, concurrency; include failed attempts and retries | Worker admission and isolated execution capacity |
| Allocated cloud compute | Allocated vCPU-seconds and GiB-seconds, instance uptime, replica count | Deployment CPU/memory allocations and maximum replicas |
| GPU training and model serving | GPU time, allocation, idle serving uptime, inference requests | Model compute admission and serving capacity policies |
| AI generation, reasoning, summaries and compaction | Input, cached-input and output tokens, provider/model rate snapshot, payer | Admission before a model turn; accepted work completes |
| Embeddings and remote batches | Input tokens, batch request count, batch pricing, payer | Embedding submission and durable batch identity |
| Object storage | Physical stored bytes, object count and storage operations | Storage write admission, including replacement size |
| Database and search storage | Table/index/TOAST bytes, WAL, search indexes, vector copies, temporary materializations | Database and search volume capacity; retention and admission of writes/jobs |
| Backups and recovery copies | Backup bytes, versions, replication and restore transfer | Backup retention, replica count and provider capacity |
| Downloads and network transfer | API bytes, direct object transfer, cross-region/provider traffic | API admission and storage/ingress delivery controls |
| Realtime collaboration | Connections, connection time, message volume and persisted document state | Connection/message admission and realtime service capacity |
| Maps, geocoding, search, OCR and other external services | Billable operations by provider; cache misses and retries | Provider operation admission |
| Email and outbound webhooks | Sends, deliveries, retries and payload bytes | Dispatch admission and provider quotas |
| Logs, traces, metrics and audit retention | Ingested bytes, retained bytes and query/egress cost | Sampling for diagnostic telemetry and explicit retention; audit evidence stays complete |
| Persistent tool runtimes | IDE/kernel/sandbox/office runtime uptime, allocations and concurrent sessions | Runtime provisioning and deployment capacity |

Elapsed worker time is not the same as cloud-billed compute. Thread CPU time does not include database CPU, child processes or GPU execution. Shared database, cache, search and idle-container costs belong in deployment measurements; assigning their entire cost to every concurrent tenant would double-count them.

The resource-limit editor measures HTTP requests and responses, worker wall/thread CPU time, object and warehouse storage, tenant-attributed PostgreSQL heap/index/TOAST storage, wrapped storage operations, geocoding and web-search operations, and collaboration activity. AI funding tracks model and embedding provider usage separately. The `external_provider_requests` counter is not a count of every outbound integration. Email, webhooks, OCR, cloud allocations, search indexes outside PostgreSQL, WAL, backups, telemetry retention and persistent runtime allocations are not included in these allowance counters. The inventory above identifies those additional cost drivers; it is not a claim that the resource editor measures the complete infrastructure bill.

## System administrator controls

Open **System Config → Resource limits** to configure the aggregate deployment ceiling, default tenant allowances, and default included AI funding. The deployment view also shows measured consumption and remaining capacity. Enable **Collect usage even without configured limits** to collect usage for uncapped tenants.

Open a tenant's settings to override its resource policy or included AI allowance. A blank AI allowance uses the deployment AI default. **Use deployment defaults** clears the tenant resource override; an explicit policy replaces the tenant default while the aggregate deployment ceiling still applies. Existing per-user AI budgets remain enforced regardless of payer. Tenant API credentials remain encrypted, write-only settings in **Tenant Config**, where system administrators can select any tenant.

Counter allowances support hourly, daily, monthly and lifetime windows. Blob/warehouse and PostgreSQL storage are separate physical capacity gauges and do not reset with a calendar period. PostgreSQL tenant attribution allocates each tenant-scoped relation's complete physical size (heap, indexes and TOAST) using PostgreSQL ANALYZE frequencies; shared tables, dead empty relations, catalog overhead and statistically unrepresented rare tenants remain deployment overhead rather than being assigned arbitrarily. Tenant settings consolidate legacy storage quotas into the blob/warehouse storage-capacity field when saved, preserving the stricter existing cap. Settings persist in the database and refresh across processes within the normal two-second configuration interval; no restart is required.

Blob and warehouse limits are checked at their write boundary. New tenant-scoped worker jobs fail closed when the configured PostgreSQL gauge is unavailable and defer once the sampled limit is exhausted. Existing accepted work completes; administrators can reclaim storage or raise the tenant allowance.

An older `default_max_storage_gb` ceiling remains an additional aggregate bound until cleared in **System Config → Object Storage**. It can be changed there without a restart.

The corresponding mutable system settings are `deployment_resource_limits`, `default_tenant_resource_limits`, `default_tenant_ai_funding`, and `metering_enabled`.

The admin editors also show deployment prerequisites. Legacy flat object stores must migrate existing objects and enable tenant scoping before tenant storage capacity can be measured reliably. A configured tenant storage cap refuses new uploads and warehouse writes while that prerequisite is missing; it never treats unattributed files as free capacity. Aggregate deployment storage controls remain available. Collaboration requires the matching service secret described below. These storage migration and service identity changes are deployment operations, not ordinary allowance edits.

## Admission and settlement

Tenant settings accept `resources.allowances` with a metric, nonnegative limit, and UTC calendar period (`hourly`, `daily`, `monthly`, or `total`). `max_concurrent_requests`, `max_concurrent_jobs`, and `max_concurrent_connections` independently bound overlapping work. `LODGE_DEPLOYMENT_RESOURCE_LIMITS` configures aggregate deployment policy as JSON. An empty policy records operations without imposing an allowance.

Worker and provider deployment/tenant reservations share one transaction. HTTP deployment admission runs at ingress, before authentication; tenant admission runs after authentication. Database advisory locks serialize competing admissions across API processes and workers only where a decision is made against a limit (an allowance or a concurrency ceiling); a reservation with no limit and every settlement only write their own `usage_admissions` row, so neither queues the whole deployment. Admission and settlement never write `usage_balances`: outstanding reservations and in-flight operations are counted from unsettled admission rows, settlement marks its row `in_balance = false`, and the `usage_balance_fold_1m` task adds settled usage to the current-window balances in the same transaction that marks the rows folded. A balance read takes the windows, the unsettled rows and the not-yet-folded rows in one statement (one snapshot), so it is exact whether or not the fold has run; the fold only keeps that read small. An operation does not start until its reservation commits. A ranged object read admits its size lookup once per key per process: stored blobs are immutable, so later readers of the same key reuse the size and pay only for the ranges they fetch. Current-window balances make quota reads independent of historical event count; individual admission records retain the history. Admissions are tenant financial records shared across project branches; project identity remains audit attribution. Switching branches does not create another allowance.

HTTP request admission takes no database lock and issues no statement per request in steady state. Each scope (the deployment, then the tenant) is admitted in three in-process steps:

- **Policy and tenant status** come from a per-process cache refreshed every 2 seconds. A suspended tenant is refused within that interval, and a policy edit applies within it. If the database cannot answer, the last cached policy serves for up to 30 seconds; after that requests get `503` with `Retry-After`.
- **`max_concurrent_requests`** is one Redis sorted set per scope, with one lease per in-flight request. Acquire is a single atomic script (drop expired leases, refuse when the set holds the ceiling, otherwise add); release removes the lease. A live process renews its leases every 30 seconds, so a long response stream keeps its slot, and a crashed process's leases expire after 90 seconds. The keyspace is one TTL-bounded key per scope with a ceiling, holding at most the ceiling in members. Redis calls time out after 0.5 seconds. When Redis fails, the circuit opens for 5 seconds and the ceiling is counted per process, so the deployment-wide ceiling becomes at most replicas times the ceiling for that time; the API keeps serving instead of refusing every request. The refusal is `429` with `Retry-After: 1`.
- **`api_calls` and `egress_bytes` allowances** are checked against a snapshot of the committed balance (refreshed every second) plus this process's unflushed usage. Within 4,096 requests (256 MiB for egress) of the limit, the request takes the exact, locked reservation described above, so the limit itself is enforced exactly. Further from the limit, a request can be admitted past it only if the whole deployment admits more than 4,096 requests inside about two seconds (roughly 2,000 requests per second). Priced tenant allowances still admit past the limit and are billed.

Request usage is recorded in aggregate: each process counts requests and response bytes per scope, metric and minute, and flushes the changed buckets every second (or after 256 requests) in one transaction. A bucket is one `usage_admissions` row per process, scope, metric and minute whose `actual` is the bucket's running total, so a flush that is retried writes the same number and the balance moves only by the difference. Invoices, `committed_usage` and the expiry sweep read these rows like any other settled admission. A process killed without warning loses at most the usage counted since its last flush (under one second); a graceful stop flushes first. Usage appears in the admin usage views up to one second late. Worker job and collaboration connection admission are unchanged.

An accepted HTTP stream is delivered completely. Its actual response bytes settle after transmission; an overrun prevents subsequent requests. The same principle applies to accepted AI turns. These allowances control admission, not an absolute maximum cloud invoice: accepted work can cost more than its reservation, and infrastructure has baseline costs.

The batch-job ceiling counts unsettled `compute_ms` admissions classified as
`job`, including legacy admissions without a class. Nested operation admissions
and the fixed serving-cache actors (`refresh_summary_projection`,
`refresh_read_cache_project`, and `refresh_property_facet_summary_actor`) do not
occupy batch-job slots. Serving work retains tenant and deployment admission,
compute/CPU reservations, allowance enforcement, and settlement. Only code can
select this class; message options cannot promote an actor. Migration `0755`
reclassifies outstanding property-facet cache reservations and records its marker
without changing their amounts, lifetime, or scope. The slot count recognizes
these fixed actors even when an older worker stamps `job` during a rolling
release.

A lost response or accounting failure never becomes zero consumption automatically. The hourly `usage_reservation_expiry_1h` task settles reservations at their reserved quantity after the hard ceiling for requests (1 hour), operations (6 hours), or collaboration connections (7 days), marks them `failed`, and records `settled_by: expiry`. Worker, AI, and unknown reservation kinds remain open until their actual usage is reconciled; age alone does not establish their usage or prove that every worker has stopped. Worker refusal defers the message. If deferral itself fails, the message is failed for broker recovery and the actor does not execute.

Azure worker admissions record the Job and execution that own them. Each minute, the scheduler checks one execution using the VM identity's read-only access to the configured worker Jobs. When Azure reports that exact execution as succeeded, failed, or stopped, it releases up to 32 of its concurrency slots and records the provider evidence for each in the audit log. Supervised VM workers hold a shared ownership lock in their process tree; the scheduler releases up to 32 of their slots only while holding the same lock after the tree exits. The uncertain usage commitment remains until reconciled. Missing identities or locks, authorization failures, unknown execution states, and missing executions do not release a slot. Historical admissions without ownership evidence require independently verified termination evidence for an operator to release the slot.

Deployment deletion workers use metered cleanup admission. An accepted stop can finish after batch-job capacity or allowances are exhausted, or the tenant is suspended. Its actual wall and CPU usage still settle normally. Admission accounting failures defer cleanup; a failed settlement retains its reservation for reconciliation. This does not release earlier reservations or admit provisioning or inference past their limits.

Model deployment lifecycle messages bind their tenant from the saved deployment for initial dispatch, recovery, and delayed successors. Scheduler or caller context cannot change which tenant's allowances and concurrency limit admit provisioning. A recorded global deployment retains deployment-wide cleanup; a missing deployment refuses dispatch. New live-serving creation still requires a tenant.

## Included AI allowance

`ai_funding.included_monthly_usd` sets the tenant's included allowance. `request_reservation_usd` reserves an estimated cost before execution. Admission considers both settled consumption and outstanding commitments. A batch reserves for its request count. When the remaining included balance is smaller than the estimate, the final accepted request reserves that remaining balance and still completes in full. Actual overrun is charged to Lodge; subsequent requests use the configured pause or customer-key behavior.

Enabling or changing an allowance does not reset the current month's recorded AI spend. Earlier token-usage records without an admission are included once, separately from funded admissions. Historical records created before payer attribution are conservatively classified as Lodge-funded; later customer-funded records do not consume the included budget.

`after_allowance` is `pause`, `customer_key`, or `bill`. `bill` keeps Lodge-funded AI running past the included amount; the monthly invoice charges Lodge-paid AI spend above the included amount at recorded cost. Customer funding requires an explicitly configured provider/model and that tenant's credential for the selected provider. Missing credentials refuse the new request; they never fall back to Lodge credentials. Embeddings keep the original model and vector dimensions, requiring the customer's key for that embedding provider. An expected artifact hash verifies model identity after the response; it never exempts a request from funding admission. Hosted encoders used under a funding policy require a registered provider/model and its configured credential route.

System administrators configure a tenant under **Tenants → Settings → Configure included AI**.
The walkthrough sets a shared monthly USD allowance for LLMs and embeddings,
selects the exact included provider/model pairs, and chooses deployment credentials
or a dedicated Lodge-paid provider key for that tenant. Dedicated keys are encrypted,
write-only, and inaccessible through tenant self-service settings. Saving the setup
records an audit event without secrets and preserves the tenant's other settings.

Models outside the included set use the tenant's own provider credentials from the
first request, without consuming the included balance. When the allowance runs out,
**Use the tenant's key** keeps the requested model and switches its payer; missing
customer credentials stop the request instead of charging Lodge. Tenant-funded usage
is paid directly to the provider, not invoiced again by Lodge. **Pause** and **Bill at
cost** apply only to the included models. Coverage does not change the active LLM or
embedding model. An empty included set funds no models. Existing policies without an
included set retain their unrestricted coverage and explicit legacy fallback route
until an administrator configures a model set.

The budget resets monthly at UTC month boundaries. Changing its amount or model set
does not reset recorded spend. The sysadmin-only GET/PUT endpoint is
`/api/admin/tenants/{tenant_id}/ai-funding`; it returns policy, usage, model choices,
and credential status, never API keys.

The credential owner is fixed before execution. A native compaction needed to complete an accepted model turn keeps that turn's payer because opaque provider state cannot be moved between accounts. Batch polling loads the payer from its persisted admission. Neither a quota nor a payer change shortens request content, context or output.

Prices are snapshotted from the model registry. Unknown platform model prices refuse new funded work. Missing provider usage retains the reservation rather than recording a free call. Google embedding usage uses its reported `usageMetadata.promptTokenCount`; see the [Google embedding response reference](https://ai.google.dev/api/embeddings). OpenAI embedding batch pricing uses the documented [Batch API discount](https://developers.openai.com/api/docs/guides/batch#overview).

ChatGPT (Codex login) is restricted to authenticated system administrators, including while working in a tenant scope. Customer users, tenant administrators, service accounts, and jobs without a system-admin principal cannot list it as an available model or load its credentials. Existing customer settings that name Codex do not override this restriction; configure an API-key provider/model for those workloads.

Codex subscription authentication is distinct from an OpenAI API credential. A customer API key requires an explicitly supported API provider/model route; it cannot replace the host's subscription login.

## Collaboration service identity

Set `LODGE_REALTIME_SERVICE_TOKEN` in both API and realtime environments before enabling collaboration allowances. The realtime server also accepts `REALTIME_SERVICE_TOKEN` as an explicit override. Docker Compose forwards the deployment variable to both services. Generate a dedicated secret with `openssl rand -hex 32`; do not reuse an AI key or a user's access token.

Only the authenticated realtime service can submit resource reports. Connection admission validates the document capability; later messages and disconnects use the persisted tenant-bound connection. A disconnect can settle after the short-lived handshake token expires. Reports from ordinary clients cannot release reservations. Missing service authentication refuses configured collaboration admission.

The token is enforced at three points so a missing one cannot silently break collaboration:

- A production deploy with realtime enabled aborts when `LODGE_REALTIME_SERVICE_TOKEN` is empty (`scripts/lib/validate-runtime-env.sh`).
- Saving a resource policy that introduces collaboration limits (`max_concurrent_connections` or a `realtime_*` allowance) is refused while the token is unset. This covers tenant create, tenant settings PATCH and PUT, and the deployment and default-tenant limits. A policy that already carries those limits stays editable, so an operator can still change or clear it.
- If a tenant still reaches collaboration with limits and no token, the API logs an error and answers the realtime server with 503. The editor then says collaboration is unavailable on this deployment, not that the viewer was denied.

`realtime_messages` limits newly accepted messages; `realtime_connection_ms` measures complete connection lifetime. `max_concurrent_connections` bounds overlapping collaboration connections independently of HTTP requests. An admitted message remains complete; the limit does not shorten document updates.

## Overage pricing and invoices

An allowance with `overage_usd_per_unit` is a soft cap: admission continues past `limit` and the invoice bills the excess. An allowance without a price stays a hard cap that refuses new work. Prices are allowed on monthly counters and on the two capacity gauges, quoted per unit:

| Metric | Unit |
| --- | --- |
| `api_calls`, `external_provider_requests` | 1,000 requests |
| `compute_ms` | worker-hour |
| `cpu_ms` | CPU-hour |
| `storage_bytes`, `database_bytes` | GiB-month |
| `egress_bytes` | GiB |
| `storage_operations` | 100,000 operations |
| `realtime_messages` | 100,000 messages |
| `realtime_connection_ms` | connection-hour |

`billing.monthly_price_usd` adds the recurring subscription line. Counters are rated from settled `usage_admissions` whose operation started in the calendar month, so work that settles after the month boundary still lands in the right month. Capacity gauges are rated on the time-weighted average of their samples across the month, not the last sample. Amounts round to cents per line.

Know what each meter measures before pricing it. `database_bytes` is a statistics-based allocation of physical size including index and table bloat, so it moves with vacuum and reindexing, not only with customer data. `cpu_ms` counts the actor thread's CPU time and undercounts subprocesses and native thread pools. `external_provider_requests` counts requests; it does not know the provider's price, so a "cost plus" term cannot be computed from it.

The daily `tenant_invoice_drafts_daily` task drafts last month's invoice for every tenant with a subscription price, a priced allowance, or billed AI, and notifies system administrators. On the **Tenant Usage** page, system administrators can preview the current month to date, generate or recompute a draft for a closed month, finalize it, and download CSV (`/api/admin/tenant-invoices`). Finalization recomputes the draft first and refuses while a priced metric has unsettled reservations in the month or a priced capacity metric has no gauge sample, because either would understate or invent usage. A finalized invoice is frozen and audited as `admin.invoice.finalize`. Lodge does not collect payment; send the finalized invoice through your billing system.

## Allowance alerts

Every 15 minutes, `usage_allowance_alerts_15m` compares each tenant's usage (settled plus pending) with its monthly and capacity allowances and its included AI amount. The first time in a calendar month that a metric reaches 80% and 100%, system administrators and the tenant's administrators receive an in-app notification and an email-digest entry (`tenant.usage.threshold`). Subscriptions never fan these out further.

## Reconciliation

In the deployed backend container, `python -m backend.modules.metering.reconcile_cli ADMISSION_ID --tenant TENANT_UUID` prints the complete admission without modifying it. In a checkout, the equivalent command is `scripts/reconcile-resource-usage.py ADMISSION_ID --tenant TENANT_UUID`. Use `--tenant deployment` for aggregate deployment records. Evidence files passed to the command must be accessible inside the environment running it.

After establishing that an operation has stopped and obtaining its actual consumption, provide `--apply --operator EMAIL --evidence-file FILE` and either `--actual QUANTITY` for a resource operation or `--usage-file FILE` for complete AI provider token usage. Settlement and the required audit record commit together. The evidence must identify how final consumption was verified. Age alone is not evidence of zero consumption.

If a worker execution is proven stopped but its actual compute is not yet
known, `--apply --release-stopped-worker-slot --operator EMAIL --evidence-file
FILE` releases that execution's concurrency slot while keeping its usage
reservation unsettled. The evidence must identify the specific terminated
worker execution; an old reservation or a missing heartbeat is not enough.
The release is audited. Reconcile actual usage separately when available; the
outstanding commitment still counts against allowances and invoice finalization
until actual usage is reconciled.
Worker attempts may have separate tenant and deployment admissions. Inspect and
release each proven-stopped admission in its own scope if both limits apply.

AI settlement errors log the admission ID and complete provider usage for recovery. They do not log the API key or prompt. Existing settled amounts cannot be silently replaced by a different number.
