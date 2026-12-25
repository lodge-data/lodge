# Self-hosted model runners

A self-hosted runner executes video events models on a GPU machine your organization operates: predictions for approved
versions, and evaluation and training for versions that offer them. The runner
pulls work from Lodge over HTTPS, the way a self-hosted CI runner does: Lodge never opens a connection to the machine,
so it works behind NAT and needs no inbound firewall rule. The runner package is `lodge_runner_host` in this
repository.

Evaluation, training, draft source runs, and run logs need runner host 1.1.0 or later (the version shows beside each
runner under **Admin > Model compute**). An older host refuses those runs with a message naming the manifest field it
does not understand, and still serves predictions.

## Trust model

- A runner executes the model version's own code with the privileges of the runner's operating-system user
  on that machine. **Approval is the gate.** Only a person with `model.release` can approve a bundle, the
  approval requires a passing evaluation or a note, and the evidence, approver, and time are kept on the version and in
  the audit log (`model.version.approved`). Candidate versions never run predictions. They run an evaluation or
  training run only when a person with `model.release` starts it, which is also required for any run of a draft
  source, because starting unapproved code on the runner is the act approval exists to control.
- A runner token (`lmr_` plus 48 hex characters) is shown once when the runner is registered or its token is replaced.
  Lodge stores only its SHA-256 digest. Disabling a runner refuses its token on the next request. Replacing the token
  refuses the old one at once. Registration, disabling, and token replacement are audited (`model.runner.*`).
- A runner sees only runs of its own tenant whose profile label it is registered for. Every request after a claim
  carries the run's lease token. A runner that lost its lease, or whose run ended, is refused and stops.
- Inputs are downloaded through capability URLs bound to one stored object each: videos through media playback grants
  (served by byte range so large downloads resume), the bundle and table snapshots through object download grants.
  They expire after the run's maximum runtime plus one hour, never later than 24 hours. The runner token is never
  sent to them.
- Run the runner as a dedicated unprivileged user. The model process inherits that user's access to the machine, so
  keep the token file and anything else sensitive out of that user's reach where possible, and do not run the runner
  as root.
- Every input is verified against the size and SHA-256 Lodge recorded, the bundle is extracted under the same archive
  rules Lodge enforced at upload, and the model starts in its run directory, which is removed afterwards. Approved code is trusted code;
  the working directory does not restrict its filesystem or network access.

## Set up

A person with the `tenant.model_compute.manage` capability connects a machine from **Admin > Model compute**:

1. Choose **Connect a GPU machine**. The walkthrough asks for a name for the machine, then whether it joins an
   existing GPU group or starts a new one. A new group needs a name, the machine's hourly cost (counted against the
   budget, never billed by Lodge), the longest run it allows, and its GPU count. The group's runner label is derived
   from its name. When the organization has no model compute budget yet, the walkthrough asks for the monthly budget
   and the most one run may cost.
2. Review and choose **Connect machine**. In one transaction Lodge registers the runner, creates or joins the group
   (a self-hosted compute profile), and adds the group and its `self-hosted` region to the tenant-wide compute policy
   and to every enabled project policy. Existing budgets are kept; a GPU run limit of zero is raised to one so the
   group can be used. A refusal, such as a machine name already in use, leaves nothing behind.
3. Lodge shows the runner token once and one command. On the machine (Linux with systemd, Python 3.11 or later, and
   `sudo`), run the command and paste the token when it asks:

   ```bash
   curl -fsSL https://app.example.com/api/model-runners/install.sh | sudo bash -s -- \
     --url https://app.example.com \
     --label gym-gpus
   ```

   The dialog shows **Connected** once the runner reports in.

The installer (`GET /api/model-runners/install.sh`, public and the same for every tenant) never takes the token as an
argument. It reads it from the terminal, or from `--token-file`, and sends it to Lodge only in the `Authorization`
header of `GET /api/model-runners/host-package`, which serves the runner host sources and their pinned lock file to an
enabled runner token. The installer verifies the archive against its `X-Content-SHA256` header and then:

- creates the `lodge-runner` system user, with its home and run scratch space under `/var/lib/lodge-runner`;
- installs the runner and its virtual environment under `/opt/lodge-runner`, owned by root so the runner's user cannot
  change them. Dependencies come from `requirements.lock` as prebuilt wheels whose SHA-256 hashes are pinned
  (`--require-hashes --only-binary=:all:`), so nothing is built from source as root;
- writes the token to `/etc/lodge-runner/token` (mode 600, owned by `lodge-runner`);
- creates the model environment at `/opt/lodge-models/venv` with the runner's `numpy` and `pyarrow`, unless
  `--model-python` names an existing interpreter. Install your model's own packages into it, for example
  `sudo /opt/lodge-models/venv/bin/pip install torch`;
- writes, enables, and starts the `lodge-runner` systemd service (shown below), and fails with the service log if it
  does not stay running.

Running the same command again upgrades the runner and installs a new token, which is how a replaced token reaches the
machine. `--uninstall` stops the service and removes the runner, its token, and its files; disable the runner in
Lodge as well so its token stops working.

Add more machines to a group with **Add a machine to this group** on the group's row. **Budget** shows the
organization-wide limits; **Edit budget** changes the monthly budget, the most one run may cost, and how many runs and
GPU runs may go at once. Projects with their own policy keep their own budgets.

Model Studio tells people when no GPU machine is available or online for a video model, and links people who can manage
model compute to this page.

### Manual installation

The installer is the supported path. To install by hand, run each label with exactly one `--env <label>=<python>`:

```bash
python -m lodge_runner_host \
  --url https://app.example.com \
  --token-file /etc/lodge-runner/token \
  --label gpu-5090 \
  --env gpu-5090=/opt/lodge-models/venv/bin/python \
  --workdir /var/lib/lodge-runner/work
```

The runner refuses a token file other users can read, and it never accepts the token as a command-line argument.
`LODGE_RUNNER_TOKEN` is an alternative to `--token-file`. It is removed from the model process's environment. The
bundle's `entrypoint` starts with `python`, which the runner replaces with that interpreter. `--idle-max-seconds` caps
the wait between polls when there is no work (default 30).

### Default runtime and shared GPU capacity

Set `compute_profile_id` through `PUT /api/admin/model-runtimes/defaults` to make
the Linux profile the tenant's training and batch default. Model and project overrides remain explicit; selecting
a default does not make an incompatible model runnable or change its compute policy.
Self-hosted execution currently supports approved custom video-model bundles.
Online model serving has a separate default and admission policy.

Runner host 1.2.0 can share a workstation with other GPU workloads:

```bash
python -m lodge_runner_host --url https://app.example.com \
  --token-file /etc/lodge-runner/token --label gpu-5090 \
  --env gpu-5090=/opt/lodge-models/venv/bin/python \
  --workdir /var/lib/lodge-runner/work \
  --gpu-lock-file /var/lib/lodge-ml/gpu.lock \
  --min-free-gpu-memory-mib 28000
```

Use the same advisory lock as other managed GPU jobs. The host reserves it only
while claiming and executing one run. Idle polling releases the lock. The memory
check also protects workloads that do not participate in the advisory lock. If any
visible NVIDIA GPU has less free memory than required, or another process owns the
lock, the runner reports presence with `available: false` and leaves admitted work
queued. GPU-probe errors fail closed without claiming. An unavailable runner never
starts a job assigned by an older server that ignores the availability field.

### systemd unit

The installer writes this unit to `/etc/systemd/system/lodge-runner.service`:

```ini
[Unit]
Description=Lodge self-hosted model runner
After=network-online.target
Wants=network-online.target

[Service]
User=lodge-runner
Group=lodge-runner
WorkingDirectory=/opt/lodge-runner/app
ExecStart=/opt/lodge-runner/venv/bin/python -m lodge_runner_host --url https://app.example.com --token-file /etc/lodge-runner/token --workdir /var/lib/lodge-runner/work --label gym-gpus --env gym-gpus=/opt/lodge-models/venv/bin/python
Restart=always
RestartSec=5
RestartPreventExitStatus=2 3
KillMode=mixed
TimeoutStopSec=60
NoNewPrivileges=true

[Install]
WantedBy=multi-user.target
```

Exit status 2 (invalid configuration) and 3 (Lodge refused the token) do not restart the service, because restarting
cannot fix either; `journalctl -u lodge-runner` says which. To add `--gpu-lock-file` or `--min-free-gpu-memory-mib`,
extend `ExecStart` with a systemd drop-in (`sudo systemctl edit lodge-runner`); rerunning the installer rewrites the
unit itself.

`systemctl stop` sends SIGTERM: the runner stops claiming, terminates the running model's process group, reports the
run as failed with "runner host shutting down", and exits.

## How a run proceeds

1. Admission reserves the profile's hourly rate for the run's maximum runtime and checks budgets, concurrency, and
   project policy, exactly as for any model run.
2. The modeling worker stages the inputs in Lodge object storage (the video is served from its stored file, and a context
   table is exported as Parquet exactly as admitted) and the run waits in **Waiting for a GPU runner**.
3. A runner polls `POST /api/model-runners/claim`. The claim is atomic: one runner owns the run. The lease lasts 90
   seconds and each heartbeat (`POST /api/model-runners/runs/{run_id}/heartbeat`, every 15 seconds) renews it and
   reports progress. The heartbeat answer carries cancellation. Runner authentication,
   branch lookup, and lease renewal use the API's reserved control database pool,
   so a saturated work pool cannot queue the renewal behind ordinary requests.
   Renewal statements and row-lock waits are bounded to five seconds; failed beats
   retry within the existing lease. A genuine outage that outlasts the lease still
   fails the run as `runner_lost`.
   Before downloading the bundle (up to 4 GiB compressed and 8 GiB expanded), the runner checks that its run directory
   has room for the archive and its extracted tree together, using the manifest's `artifact_extracted_bytes`. A runner
   short of disk fails the run with the space it needs instead of filling the disk partway through extraction.
4. The runner uploads what the run produced (`PUT /api/model-runners/runs/{run_id}/outputs/{name}`, at most 50 MiB
   each, the `/api/` request body limit) and completes the run (`POST /api/model-runners/runs/{run_id}/complete`).
   - **Predictions:** `predictions.parquet`. Lodge checks that the reported file matches the upload's SHA-256, size,
     row count, and columns, writes the result manifest, and finalizes the result into the model's prediction Data
     Table with lineage.
   - **Evaluation:** `metrics.json` is read by the runner and reported in the result manifest as numbers. Lodge keeps
     them with the run and the manifest is the evidence an approval is judged on.
   - **Training:** the bundle (`model-bundle.zip` or `.tar.gz`) is uploaded in ordered 32 MiB parts, each verified by
     SHA-256, and the result names the whole bundle's SHA-256. Lodge reassembles it, verifies it, applies the upload
     rules, and registers a candidate version.
   - **Run log:** `run.log`, the last 1 MiB of the model's printed output (the first line says when it was cut), is
     uploaded after the model exits, even when the run failed or was cancelled. `GET /api/model-runs/{run_id}/log`
     serves it to people who can read the model.
   - **Draft source:** a run of a model's draft carries a `source_overlay` in its manifest, a JSON document of files to
     write and files to delete. The runner downloads it, verifies its SHA-256, and applies it to the extracted bundle
     before reading `lodge-model.json`, refusing any path that is absolute, contains `..`, or passes through a link.
5. The declared hourly rate from the first heartbeat to completion is recorded as the run's actual cost.

## Cloud runners on Azure Container Apps Jobs

A registered runner can be an ephemeral cloud runner instead of a machine that is always on. When a run with one of
that runner's labels reaches **Waiting for a GPU runner**, the modeling worker starts one execution of a manually triggered Container
Apps Job on the serverless T4 profile (`gpu-t4` in your Container Apps environment). The execution runs the
ordinary runner with `--once`: it claims the oldest waiting run for its label, runs it, uploads its outputs, and exits.
The run's provider stays `self_hosted` and the runner protocol is unchanged, so the run proceeds exactly as described
above. The execution is recorded on the run under `provider_state.cloud_runner` (job, execution, number of starts, last
status and when it was read, and the last Azure error while a call is being retried).

### Set up

1. Register a runner for the tenant in **Admin > Model compute** with the label the GPU profile uses, for example
   `gpu-t4`, and copy its token. The token belongs to that tenant: an execution only ever claims that tenant's runs.
2. Build the image from the repository root and push it to the private registry:
   `docker build -f docker/model-runner-gpu/Dockerfile -t <registry>/lodge-model-runner-gpu .`
   The image holds the runner and its standard runtime as the Linux installer lays them out, `ffmpeg`, and a model
   environment at `/opt/model-venv` installed from the hash-pinned `docker/model-runner-gpu/requirements.lock`
   (CUDA 12.8 PyTorch).
3. Create an Azure Container Apps Job in the resource group of
   `LODGE_MODEL_AZURE_RESOURCE_GROUP` with the image digest, the registry and its pull identity, the Lodge origin, the
   runner label, and the runner token (a Job secret). Executions get the whole NC8as-T4 profile (8 vCPU, 56 GiB, one
   T4) and are stopped by Azure after `replicaTimeoutSeconds` (default 21900, six hours plus startup). Runs whose
   maximum runtime is longer need a larger value.
   The pull identity is used by Azure only: `identitySettings` keeps its tokens out of the container, because the
   execution runs model code. Keep that setting when changing the Job.
4. Deploy `modules/model-runner-gpu-job-launch-access.bicep` with the principal ID of the worker identity
   (`lodge-consumption-workers`). It may start the Job, read its executions, and stop them, and nothing else.
5. Map the runner (its id from **Admin > Model compute**) to the Job on the workers:

   ```bash
   LODGE_MODEL_RUNNER_ACA_JOBS='{"a0000143-0000-4000-9000-000000000143": "lodge-model-runner-gpu"}'
   ```

   A run starts the Job only when the mapped runner belongs to the run's own tenant, is enabled, and has the run's
   label. Disabling the runner (or replacing its token without updating the Job secret) stops new executions, and runs
   then wait for a machine as before. Keys must be runner ids and values Container Apps Job names, or the workers
   refuse to start. The Job is addressed in `LODGE_MODEL_AZURE_SUBSCRIPTION_ID` / `LODGE_MODEL_AZURE_RESOURCE_GROUP`
   with `LODGE_MODEL_SERVING_AZURE_API_VERSION`. An empty mapping (the default) turns cloud runners off.

### Lifecycle

- **Start.** One execution per run. A retried lifecycle step finds the recorded execution and watches it instead of
  starting another. Azure throttling (429), server errors, and network failures are retried with backoff up to
  `MODEL_AZURE_RECONCILE_MAX_FAILURES` attempts. Any other refusal, such as a missing permission or setting, fails the
  run at once as `cloud_runner_start_failed` with Azure's message.
- **Watch.** While the run is unclaimed, the worker checks for the claim every `MODEL_RUNNER_POLL_INTERVAL_SECONDS`
  and reads the execution's status from Azure once a minute.
  An execution that failed or was stopped before the run was claimed fails the run at once as
  `cloud_runner_exited_without_claim`, instead of after the 24 hour claim timeout. An execution that exited cleanly
  without claiming this run claimed an older waiting run with the same label, so this run gets a fresh execution, at
  most three in all, as long as the mapped runner still applies.
- **Stop.** The worker asks Azure to stop the execution whenever the run fails or is cancelled (including
  `runner_unavailable`, `runner_lost`, `max_runtime_exceeded`, and `cloud_runner_status_failed`), and when the run is
  still running a lease period (90 seconds) after a cancellation the runner has not reported. A stop is attempted once. If Azure refuses it, the error is logged
  and recorded as `stop_error`, the run's outcome is still recorded, and the execution ends at its replica timeout.

### Cost

Executions are billed by Azure for the profile's time, from replica start to exit. Lodge records the run's cost the
same way as for any runner: the GPU profile's declared hourly rate from the first heartbeat to completion. Declare the
serverless T4 rate on the profile. Image pull and startup before the first heartbeat (several minutes for the CUDA
image) are not metered on the run.

## Inspecting evaluation examples

In the model workspace, **Evaluate** lists independent runs. Select a run and a comparison
to inspect predictions beside recorded answers, numeric differences, and the complete
example context. Results are paginated against the run's immutable output transaction.
Video and image references use the project's normal media permissions; a video comparison
can seek to recorded timestamps and step frames when its frame rate is known. Labels,
review notes, and confidence belong in the context columns so an uncertain label stays visible.
Exact equality is shown separately from the evaluator's aggregate quality metrics.

The built-in tabular evaluator writes examples automatically. A custom evaluator on runner
host **1.3.0 or later** writes all three files into its output directory:

- `metrics.json`: the existing finite numeric metric object.
- `predictions.parquet`: every evaluated example, including predictions, recorded answers,
  identifiers, and any context/media references.
- `evaluation.json`: the column mappings, for example:

```json
{
  "schema_version": 1,
  "case_id_column": "example_id",
  "comparisons": [
    {"label": "Category", "prediction": "predicted_category", "actual": "label"},
    {"label": "Event times", "prediction": "predicted_seconds", "actual": "label_seconds", "kind": "time"}
  ],
  "context_columns": ["label_source", "review_notes"],
  "media": {"kind": "video", "asset_column": "video_id", "time_column": "start_seconds"}
}
```

`kind: "time"` identifies seconds within the source video; single values and arrays are
seekable. Use `kind: "image"` to compare predicted and reference image File IDs together in
the inspector. Other comparisons accept numbers, categories, text, arrays, or objects. Media is
optional: `video` names a project Video ID, while `image` names a project File ID. Arbitrary
external URLs are not accepted. Column names must exist in the Parquet output; duplicate
comparison labels, incomplete output pairs, and mismatched hashes/counts are rejected.
The complete Parquet artifact, mapping, snapshot transaction, and input/output lineage
are retained with the run. Export and data access controls apply to reading the examples.

Metrics-only evaluations remain readable, with an explicit absence of examples. Re-run
the evaluator with example output to inspect predictions; historical runs are not rewritten.

## Live M1, M2 and M3 inference

Runner host 1.4 adds live inference to the existing authenticated claim loop. A
tenant's enabled runner can advertise a ready local model using
`--inference-config`. Older runners continue to handle batch jobs and do not
receive live inference. Live requests still require a ready approved deployment
and pass the same model access, input, quota, concurrency, and budget admission.

The configuration contains a `services` array. Each entry supplies:

| Key | Required value |
| --- | --- |
| `url` | Explicit HTTP loopback origin of the existing model service. Remote URLs, credentials, paths, and redirects are refused. |
| `token_env` | Name of the service token environment variable available to the runner. Token values are never command arguments. |
| `specification_file` | Complete independently reviewed managed model specification. |
| `specification_sha256` | Independent SHA-256 pin for those exact specification bytes. |
| `runtime_source_dir` | Immutable Python source release used as the serving process working directory. |
| `runtime_source_sha256` | Independent digest of every `.py` file in that release, ordered by relative path: 4-byte big-endian UTF-8 path length, path bytes, then complete file bytes. |
| `model_dir` | Local directory containing every declared artifact file with the exact reviewed size and SHA-256. |
| `max_request_rows` | Maximum whole-request row count this service can execute locally; defaults to one. |
| `max_request_bytes` | Maximum complete canonical input size for local execution; defaults to 1 MiB. |

The listener must run the expected Lodge serving module from that independently pinned source release. Its actual Python version and reported loaded package versions must match every approved environment field. Source changes, added Python files and unrecognized environment fields make the local service ineligible. The listener's process must serve that model directory. M2 must use the CPU device;
its complete artifact digest, embedding dimension and sequence length must agree.
M3 must report the reviewed metadata, render/prompt contract, context length and
lossless context-window policy. It must own the same GPU lock used by
`scripts/ml-local serve-m3`. The runner recognizes the scorer's resident GPU
memory while refusing foreign GPU compute processes. CPU M2 remains eligible
when the GPU is busy.

M1 requires the complete base and adapter files listed in its reviewed managed
specification, together with the pinned `extractor_meta.json`. Set
`LODGE_M1_RUNTIME_PYTHON` and `LODGE_M1_SERVING_TOKEN` in the machine's protected
`~/.config/lodge/ml.env`, then start `scripts/ml-local serve-m1 --model-dir PATH
--port PORT --max-length 32768`. Its inference service accepts one document row
per request and the `er-v9` prompt contract. The runner verifies every model
file, the serving source and runtime identity and requires the shared GPU lock.
M1 prefills the complete prompt in chunks to reduce peak GPU memory use.
Requests that exceed the complete context or output window fail rather than
returning a shortened extraction.

Runner host 1.5 includes standard model downloads and the reviewed source needed
to serve M1 and M3. Upgrade an existing runner before following these steps.
After connecting the machine, list the available standard models and their
specification hashes with the runner's own token:

```bash
cd /opt/lodge-runner/app
sudo -u lodge-runner /opt/lodge-runner/venv/bin/python -m lodge_runner_host.standard_models \
  --url "$LODGE_ORIGIN" --token-file /etc/lodge-runner/token --list
```

Review the model and hash, then download it to a new directory on that machine.
Choose an unused loopback port for its service. The command checks the published
specification and every complete file and writes `inference.json` with the
model, source, and runtime identity pins. An interrupted or failed download
does not leave an active model directory.

```bash
sudo -u lodge-runner mkdir -p /var/lib/lodge-runner/models
sudo -u lodge-runner /opt/lodge-runner/venv/bin/python -m lodge_runner_host.standard_models \
  --url "$LODGE_ORIGIN" --token-file /etc/lodge-runner/token \
  --model "$PUBLICATION_ID" --specification-sha256 "$REVIEWED_SPEC_SHA256" \
  --destination "$MODEL_DIRECTORY" --port "$MODEL_PORT"
```

Provision a Python 3.12 environment on the machine with the versions in the
downloaded `specification.json`. M1 needs PyTorch, Transformers, PEFT, FastAPI,
and Uvicorn; M3 needs its pinned vLLM, PyTorch, Transformers, FastAPI, and
Uvicorn. For example, create one environment for the selected model:

```bash
sudo -u lodge-runner python3.12 -m venv /var/lib/lodge-runner/model-venv
# M1:
sudo -u lodge-runner /var/lib/lodge-runner/model-venv/bin/pip install \
  'torch==2.13.0' 'transformers==5.14.1' 'peft==0.20.0' 'fastapi==0.141.1' 'uvicorn==0.52.4'
# M3, in a separate environment:
sudo -u lodge-runner /var/lib/lodge-runner/model-venv/bin/pip install \
  'vllm==0.32.0' 'transformers==5.19.0' 'fastapi==0.136.3' 'uvicorn==0.52.1'
sudo -u lodge-runner /var/lib/lodge-runner/model-venv/bin/pip install --no-deps \
  --index-url https://download.pytorch.org/whl/cu130 'torch==2.13.0+cu130'
```

Run the corresponding serving module from `/opt/lodge-runner/app` on
the selected loopback port. Start it under `flock --nonblock --no-fork` using
the same lock file passed to the runner. M1 uses
`training.extractor.serving.server --model-dir "$MODEL_DIRECTORY/model" --port
"$MODEL_PORT" --max-length 32768`; M3 uses
`training.m3.serving.server --model-dir "$MODEL_DIRECTORY/model" --port
"$MODEL_PORT"`. Supply `LODGE_M1_SERVING_TOKEN` or `LODGE_M3_SERVING_TOKEN` to
the model service and runner through the protected
`/etc/lodge-runner/inference.env` file; generate a unique secret and never put
it on the command line. For a new machine, create both secrets without printing
them or replacing an existing file:

```bash
sudo sh -c 'set -C; umask 077; printf "LODGE_M1_SERVING_TOKEN=%s\nLODGE_M3_SERVING_TOKEN=%s\n" \
  "$(openssl rand -hex 32)" "$(openssl rand -hex 32)" > /etc/lodge-runner/inference.env'
```

Create a systemd unit for the selected model. Replace `MODEL_PYTHON`,
`MODEL_DIRECTORY`, and `MODEL_PORT` with the environment, downloaded directory,
and port chosen above:

```ini
[Unit]
Description=Lodge standard model service
After=network-online.target

[Service]
User=lodge-runner
Group=lodge-runner
WorkingDirectory=/opt/lodge-runner/app
EnvironmentFile=/etc/lodge-runner/inference.env
Environment=VLLM_USE_FLASHINFER_SAMPLER=0
ExecStart=/usr/bin/flock --nonblock --no-fork /var/lib/lodge-runner/work/gpu.lock MODEL_PYTHON -m training.extractor.serving.server --model-dir MODEL_DIRECTORY/model --port MODEL_PORT --max-length 32768
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
```

For M3, use `training.m3.serving.server` in `ExecStart` and omit
`--max-length 32768`. Save the unit as
`/etc/systemd/system/lodge-standard-model.service`, then run
`sudo systemctl daemon-reload` and
`sudo systemctl enable --now lodge-standard-model.service`.

Re-run the installer with the original URL and labels, the existing runner token
file, `--inference-config "$MODEL_DIRECTORY/inference.json"`, and
`--gpu-lock-file /var/lib/lodge-runner/work/gpu.lock`. The installer preserves
these settings on later upgrades. Use that same lock for the model service;
one GPU lock admits one model service at a time.

The existing active-request metric marks an occupied service busy. Both declared
row and byte limits apply before a local claim and again before forwarding. A
request exceeding local capacity is never split or shortened to fit the local
runner. Standard model requests fail if the tenant runner cannot accept them.

Never overwrite a running service's files to make a checksum pass. Prepare a
separate immutable serving directory from fully verified approved bytes and
activate its own loopback service. Existing active work and model pins stay in
place until the replacement has been verified.

Capabilities expire after 15 seconds without a report. A matching local model
has up to five seconds to claim the request. Local execution receives at most
30 seconds or one quarter of the profile's request deadline, whichever is
smaller. Standard M1 and M3 publications use the full request deadline on the
tenant runner and fail when it is unavailable; they do not use Azure fallback.
For other deployments, Azure receives the remaining deadline after busy, offline, or transport
failure; the previous local lease is fenced first. Current access, exact model
identity and budget are checked again before Azure starts. Only one result is
saved. Late local results cannot replace it. An unavailable identity before a
claim is recorded as `runner_identity_unavailable`; invalid identity, input,
context, or model output after a claim is terminal and cannot trigger fallback.

Complete input, provider response and normalized output remain in the request's
project storage. Route, runner and fallback reason accompany the saved result.
Local inference accrues no Azure cost; Azure time is accounted separately.
Cancellation fences publication immediately. An already running provider call
may finish; its complete late evidence and accrued cost are retained without
changing the cancelled status. The runner retains unacknowledged local evidence
under its private `inference` directory and removes an acknowledged copy only
after Lodge has stored it.

## Troubleshooting

| What you see | Meaning and fix |
| --- | --- |
| Run stays in **Waiting for a GPU runner** | No enabled runner with the profile's label is polling. Check `journalctl -u lodge-runner`, its group, and that **Admin > Model compute** shows it **Online** (it reported within two minutes). After 24 hours unclaimed the run fails as `runner_unavailable`. |
| Run failed with `cloud_runner_start_failed` | Azure refused to start the mapped runner's Container Apps Job. The message holds Azure's reason, usually a missing role assignment (`model-runner-gpu-job-launch-access.bicep`), a wrong Job name in `LODGE_MODEL_RUNNER_ACA_JOBS`, or missing subscription or resource group settings. |
| Run failed with `cloud_runner_exited_without_claim` | The cloud runner's execution ended before it claimed the run. Its console log in Azure says why: an image pull failure, a refused or replaced runner token (exit 3), or Lodge unreachable from the environment. |
| Run failed with `runner_lost` | The runner stopped reporting and its lease expired (machine restart, network loss, process killed). Lodge does not hand the run to another runner, because the first one may still be running it. Start a new run. |
| Run failed with `runner_failed` | The runner reported a failure. The message holds the reason, for example the last lines of the model's error output or a checksum mismatch. The runner's own log has the full text. |
| Run failed with `max_runtime_exceeded` | The run kept reporting past its maximum runtime plus five minutes. Raise the run's runtime (up to the profile's limit) or speed up the model. |
| Runner exits with code 3 | Lodge refused the token: the runner was disabled or its token replaced. Replace the token in Lodge and rerun the install command, or connect the machine again. |
| Installer says Lodge refused the token | The token was mistyped, replaced, or its runner disabled. Copy it again, or choose **Replace token** on the machine's row and rerun the command. |
| Installer stops at Python or venv | Install Python 3.11 or later with its `venv` module, for example `sudo apt install python3.12 python3.12-venv`. |
| Runner refuses to start: token file permissions | Make the token file readable only by the runner's user (`chmod 600`). |
| Run failed with "defines no entrypoint for evaluate" (or train) | The bundle's `lodge-model.json` has no `entrypoints.evaluate` or `entrypoints.train`. Add it, with the `evaluation` or `train` input and the `metrics` output declared. |
| Run failed with a `metrics.json` message | The model must write a non-empty JSON object of finite numbers. The message says which metric or what was wrong. |
| Training failed with "The trained bundle was rejected" | The bundle the model wrote failed the upload rules, for example no `MODEL_CARD.md`. The message holds the reason. |
| Run failed with "draft source rejected" | The draft held a path the runner will not write. The message names it. |
| Bundle upload refused | The message names the problem: a missing or invalid `lodge-model.json`, a missing or empty `MODEL_CARD.md`, an unsafe archive entry, or a file larger than the 512 MB limit (shrink or quantize the weights; weights must ship inside the approved bundle). |

Settings (environment variables with the `LODGE_` prefix): `MODEL_RUNNER_LEASE_SECONDS` (90),
`MODEL_RUNNER_HEARTBEAT_INTERVAL_SECONDS` (15), `MODEL_RUNNER_ONLINE_WINDOW_SECONDS` (120),
`MODEL_RUNNER_POLL_INTERVAL_SECONDS` (15), `MODEL_RUNNER_CLAIM_TIMEOUT_SECONDS` (86400),
`MODEL_RUNNER_RUNTIME_GRACE_SECONDS` (300), `MODEL_RUNNER_MAX_OUTPUT_BYTES` (52428800),
`MODEL_RUNNER_CAPABILITY_MARGIN_SECONDS` (3600), `MODEL_RUNNER_CAPABILITY_MAX_SECONDS` (86400),
`MODEL_BUNDLE_MAX_BYTES` (2147483648), `MODEL_BUNDLE_MAX_EXTRACTED_BYTES` (8589934592), and
`MODEL_RUNNER_ACA_JOBS` (`{}`, runner id to Container Apps Job).

Live inference lease heartbeats use the reserved control connection pool with a
five second statement and row-lock wait limit. A failed heartbeat retries within
the existing attempt deadline; it cannot leave that pool waiting indefinitely.
