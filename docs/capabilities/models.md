---
hide_table_of_contents: true
title: Models
description: Train, evaluate, release, batch-score, and serve governed project models.
---

import AnnotatedScreenshot from '@site/src/components/AnnotatedScreenshot';

# Models

Lodge models are project assets connected to immutable Data Table transactions. A model records its task, target,
input and output schema, training configuration, versions, evaluations, release channels, deployments, predictions,
lineage, and audit history. Training never runs on the Lodge API host or the general control-plane worker.

Models are normal governed Lodge assets managed together in the project's singleton **Models** workspace. The
workspace is a portfolio workbench: select any model in its compact rail, then develop, run, evaluate, version,
release, deploy, document, and observe it without creating a workspace per model. Operators can create a model from
the project **New** menu or inside Models. Creation always uses the model form because a valid tabular model requires an exact
versioned Data Table, task, target column, and initial no-code or code development mode, and a video events model
requires its uploaded model file.

<AnnotatedScreenshot
  src="/img/models/new-model-wizard.png?v=aacb355b2fc7"
  width={688}
  alt="The guided New model wizard."
  caption="The guided New model wizard names the model and captures its plain-language purpose before setup."
  callouts={[]}
/>

Platform models use the same asset lifecycle. A release policy may mark one
asset as the default entity encoder or default resolution scorer; those roles
are visible in the portfolio rail, portfolio table, and model info page. The
role is descriptive until the asset has an approved version, active release,
ready deployment, and approved model card. Resolution configuration exposes a
default scorer only when that complete chain agrees with the model identity and
render version reported by the live scorer. A process URL alone never creates a
selectable model.

An organization administrator can use **Admin → Model Compute → Standard models →
Enable** after setting a compute budget and allowing GPU work. This adds the
published profiles to the organization's inference policy without changing an
existing policy's budget or project-specific restrictions. A policy it creates
allows as many concurrent requests as the standard profiles can serve (requests
per replica times replicas, summed), capped at the number of worst-case requests
the monthly budget covers; GPU training concurrency does not limit live serving. The Models workspace
lists standard M1 extraction and M3 resolution publications. Add an available
publication to the project using an allowed serving profile. The
organization supplies the model runner and compute; M1 and M3 do not fall back to
shared compute when its runner is unavailable. An unavailable publication shows
the reason, such as a missing serving policy or compatible profile. A published
model must also pass its retained security, complete-context, and provider checks.

An explicitly selected entity encoder stays pinned to its exact ready deployment
and active release when the default channel changes. Its approved version, model
card, organization, project, branch, and original source access must remain valid.
A stopped deployment or superseded release cannot supply embeddings. The embedding
cache identity follows the model version and artifact hash, so moving the same
version between release channels does not relabel historical embeddings.
Model Asset encoders recheck the saved delegating person's current model and
source permissions before refreshing embeddings or reusing cached candidate
inputs. This applies when refresh is skipped and when a background job resumes;
cached data does not preserve a revoked grant. Native contract and chat admission
save signed authority for the exact contract version and approved model identity.
An unchanged automatic contract can retain that authority during source ingestion,
including machine ingestion, while keeping the source actor and credential origin
in the audit trail. API keys and service accounts cannot create native model
delegation. Legacy or invalid authority requires a signed-in person to authorize
the contract again; changing the authentication signing key also invalidates it.

A resolution contract that pins a configured M3 scorer carries the same kind of
signed authority. Saving the contract as a signed-in person, or through that
person's chat agent, authorizes automatic M3 use for that exact contract version
and its model, version, deployment, model card, served model ID, and render
version. Resolution workers, including automatic and cross-project linking runs,
request inference as that person and recheck that they are still active and may
use the deployment before every batch. A contract with missing, altered, or
outdated authority holds its run with a message asking a signed-in person to save
the contract again; it never switches to another scorer. Source ingestion keeps
the authority only while the M3 selection is unchanged, and changing the selected
model requires a new save by a person who can use it.

A configured M3 run keeps no more requests in flight than the deployment's
inference policy allows. When the policy's concurrent-request or per-minute limit
refuses a batch, the run waits with increasing pauses and sends the same batch
again, for up to ten minutes. A refusal records nothing, so a later admission is
not billed twice. Past that wait, or at once for the daily request limit, the
monthly or per-request budget, or the organization's compute allowance, the run
holds with the policy's reason. It never drops pairs or switches scorers.

The run also keeps no more batches in flight than its worker's database pool can
serve at once. Each batch uses one connection at a time for its work, borrows
one more for a moment to check the requester's signed serving intent (the run
keeps one free for that), and uses none while the model computes, so raising the policy's concurrency past the pool never makes batches
queue for connections; the pool, not the policy, then sets the run's pace.

A scale-to-zero M3 deployment that is asleep cannot answer the first request:
the replica pulls its image and loads weights for about 8-10 minutes, and Azure
answers 502, 503, or 504 (or the request times out) meanwhile. Model Workspace
records that request as failed with `model_app_unavailable`. A resolution run
then shows "Starting M3", checks the model app's health every 15 seconds for up
to 20 minutes, and sends the batch again as a new request once the app reports
ready. A batch gets at most three attempts. Any other failure, such as a model
server error, a mismatched response, or a policy refusal, holds the run at once.
A direct inference request through the API does not wait: it returns the same
`model_app_unavailable` error (HTTP 503) for the caller to retry.

Separately trained Lodge platform artifacts are registered with
`backend/scripts/ops/register_managed_platform_model.py`. The import creates the
approved version, production release, queued deployment, and approved model card.
The deployment worker verifies the complete artifact identity before marking the
service ready. Managed versions retain
their artifact, manifest, environment-lock, and evaluation hashes without
inventing a project training run. Because these artifacts are built and
promoted outside the project, their workspace omits project training,
evaluation, and release-authoring controls. Operators inspect the governed
version, deployment, model card, and telemetry without being offered controls
that cannot modify the immutable managed artifact.

To register a newly reviewed version under an existing managed model, supply
`--model-id`, `--expected-model-version`, an unused staging `--channel`, `--spec`,
`--spec-sha256`, `--spec-source`, `--project-id`, and `--actor-email`. The byte hash
and immutable source locator must come from the independently reviewed platform
specification. The default is a dry run; `--apply` creates the new version, original
access evidence, approved card, and staging release. An exact retry reuses that
registration. This mode preserves the model ID and existing releases, deployments,
compute policies, profiles, and role defaults.

Deploy the staging release through the ordinary deployment API and inspect its
persisted progress, cancellation, and verified ready state before changing the
model's configured role channel or pinned consumer references. Existing deployment
quotas apply to staging overlap. An older version or inference result without original
access evidence remains uncertified; a new registration never rewrites its history.

A model's ordinary asset route is an info page, not another Models tab. It presents the model profile, prediction
contract, lifecycle status, current model card, lineage, citations, quality, and activity even when no compute policy
has been configured. **Open in Models workspace** deep-links to the project workbench with that asset selected.

API clients can include `expected_config_version` when patching a model, using the
`config_version` from their latest read. A concurrent change returns HTTP 409 with
`model_configuration_conflict`; the rejected request changes no model fields,
version, or configuration event. Reload and merge the current values before retrying.
Requests without this optional precondition keep the existing update behavior.
Registering a new managed default preserves the previous model's current settings
and advances its configuration version when clearing its default flag.

## Lifecycle

1. Create a classification or regression model from a Data Table transaction. Lodge freezes the complete source
   transaction, schema, target, and training contract.
2. Start a training run with a compute profile allowed by the effective project or tenant policy. Lodge reserves the
   maximum cost, checks local concurrency and GPU limits, checks Azure regional VM-family quota, stages immutable
   inputs, and creates an Azure ML serverless command job.
3. Inspect persisted progress, provider state, resource telemetry, accrued cost, and the complete terminal error.
   Cancellation remains available while the run is active.
4. Run an independent evaluation against another frozen transaction. Approval requires the recorded evaluation and
   the model's release gates to pass.
5. Release the approved immutable version to a named channel. Releasing a newer version supersedes the prior release
   without changing its evidence.
6. Run batch prediction to create a Data Table, or deploy the release for live inference. Both paths retain the exact
   model version and input/output lineage.

The deployment workbench's **Test live model** form follows the model's input schema.
During a prediction it shows whether the request is waiting for the tenant runner,
running locally, or running on Azure, including when Azure follows an unavailable
local runner. **Cancel prediction** cancels that exact saved request. Refreshing the
tab resumes its progress without submitting another prediction; interrupted HTTP
connections also recover the saved result. Input rows and prediction values are
not stored in the browser's resume metadata.

## Access to saved results

A branch can use an approved model from Main for batch prediction on its own tables or on an
unchanged table inherited from Main. The run and its tracking stay on that branch, and its exact
input snapshots keep the same access checks as other model runs. Training and evaluation require
a model owned by the selected branch.

A run saves the read and export requirements of its complete inputs before staging them. Its versions,
logs, metrics, model cards, prediction tables and Library archives retain those original requirements.
Removing a source rule does not make a previously protected result public. Reads also check current
source restrictions and the current person's access; background execution uses the person who started
the run. A person may read a result while its separate export restriction still prevents downloading it.

Later row restrictions follow the rows the run actually consumed. Unrelated rows appended afterward do
not become model inputs. Lodge verifies stored row authentication and matches original row identities;
when IDs are absent it requires an exact match of complete row values and their duplicate counts.
Missing, changed or ambiguous identity prevents disclosure instead of guessing which rows are original.
An unchanged captured input snapshot does not need another full row scan.

Older saved content without original access evidence cannot be certified from today's rules. Lodge
returns an actionable conflict and keeps the complete stored content; create a reviewed model version
and rerun with verified current inputs. Historical rows without stored authentication also require a
fresh verified run once their original table head changes. Library transfers include complete admitted
model content or refuse the transfer; they never silently omit a protected output.

Entity encoder vectors retain the exact inference request that produced them, including the records
and scalar fields actually rendered. Resolution checkpoints freeze those original request identities;
refreshing the cache cannot replace a completed result's input evidence. Reading a historical result
requires current model and original input access, without requiring another inference or a live
deployment. Legacy vectors without a receipt require an authorized refresh; missing historical input
evidence returns a conflict and requires a new run. Before downgrading the custody schema, operators
must hold every runtime that reads or writes its receipt links. First activation requires all encoder
writers, including API standbys and external workers, to converge; older writers must remain inactive
once receipt links exist. Rollback must preserve compatible input-access guards; dropping receipt
links does not make an older runtime safe to serve protected history.
Preparation at `0754a` keeps generic/Gemini embedding writes available. Receipt-linked
vectors and protected input checkpoints, including empty runs and stale callbacks,
cannot be published until actual `0754b` activation. During preparation, older
serving callers cannot read or write back new requests with verified schema
evidence; only their original unknown legacy form retains its compatibility path.
Activation stays pending until every running API generation and background
executor uses the compatible release; operators retire obsolete writers through
the normal graceful controls.

Reviewed decisions, merge history, and correction exports retain the original managed model run's
input requirements. Reviewing an outcome or promoting branch history does not make its snapshots or
predictions public. Missing original model identity prevents disclosure; the server-owned origin is
preserved independently of mutable review links and omitted from normal response metadata.
A completed review returns a committed-action receipt when its result becomes unreadable, including
when an accepted merge retires an original input. The review remains saved; the workbench clears
the old result and reports that its details are restricted instead of retrying the action.
Accept, reject and specialize responses distinguish full results with `type: "review_result"`
from receipts with `type: "committed_action"`, the original decision ID, action and
`results_withheld: true`. Receipts contain no result snapshots, predictions or evidence.
Managed encoder terminal notifications expose job identity, status, timing and an explicit withheld
indicator. Full counts and provider errors remain in the protected run details.

Model Studio lists currently available runs, versions, and releases and shows a notice when
retained entries lack original evidence. New reviewed work remains usable alongside that
history. Ordinary list requests remain strict; an API caller may explicitly request
`available_only=true` and inspect `X-Lodge-Missing-History-Count` for omitted legacy entries.
That request also leaves out entries whose original inputs the caller may not open, and
`X-Lodge-Restricted-History-Count` reports how many. Refusals of the caller, the model or the
project, and evidence that changed after it was saved, still fail the request. No historical
content is re-signed.
Model Studio first shows recent verified runs and versions while it loads the rest, with a
notice until that load finishes. Run-history API callers can page with `limit` and `offset`;
version-history callers can use `limit` to request the newest versions. When verification
has not finished, `X-Lodge-Pending-History-Count` reports the entries still being checked.

## Video models you bring

A **video events** model is trained outside Lodge and runs on a GPU machine your team operates. It reads a project
video, plus an optional supporting table such as a play-by-play, and writes a table of the events it finds.

1. Choose **Events in a video (bring your own model)** when creating a model, then upload the model file: a `.tar.gz`
   or `.zip` holding the code and weights with `lodge-model.json` and `MODEL_CARD.md` at its root. Lodge checks every archive entry
   (no absolute paths, `..`, links leaving the archive, or device files), bounds its expanded size, and records the
   exact bytes as version 1. A bundle may be up to 4 GiB compressed and 8 GiB expanded. Lodge copies, hashes and
   checks it in a background job, so the upload screen shows the job's progress and **Stop** cancels it before the
   version is recorded. Later uploads under **Versions** become new versions. `MODEL_CARD.md` is required: it
   becomes the version's model card (see below), so every version documents itself.
2. A person with `model.release` approves a version, either on a successful evaluation of it (see below) or with a
   note saying how they checked it. The evidence, approver, and time are stored on the version and in the audit log.
   Only approved versions run predictions.
3. **New run** under **Runs** picks the video, the optional supporting table, the version, and a GPU runner profile. The
   dialog shows whether a runner with that profile's label is online. The run is admitted like any other: budget,
   concurrency, compliance, and policy checks apply, and the caller must be allowed to read the video's bytes.
4. A runner claims the run, downloads the bundle and inputs, runs the model, and returns its results. The runs table
   shows each step in plain language (waiting for a GPU runner, running on a named runner, writing results) with the
   runner's own progress, and **Cancel** reaches the runner through its next progress report.
5. Results land in a Data Table for the admitted model version and video. Repeating that version on the same video
   adds a new snapshot to its table. A different version creates a separate table, so experimental results cannot
   refresh an existing version's downstream mappings. Lineage links the video, supporting table, and model to each snapshot.

Existing tables created before version isolation remain intact. New runs use version-specific output tables;
connect downstream mappings to those tables deliberately after reviewing the new results.

A pipeline can protect reviewed identities when a model produces a complete snapshot of a group. In the
pipeline definition API, configure the same `identity_guard` on both the `model_predict` node and its
`datatable_materialization` node. Its `group_column` names the group, `identity_column` names the
record key, and `compare_columns` names identifying evidence. All must map directly to properties
with the same names; group and identity keys must be strings, and the identity column must be the
mapping's sole identity column. For example:

```json
{"group_column": "batch_id", "identity_column": "record_id", "compare_columns": ["category", "start_time"]}
```

Before replacing the previous prediction mapping and again before mapping records, Lodge requires a
complete readable snapshot and access to every active record of the mapped type in the selected
branch. Unrelated project assets or unused permission combinations do not block the check.
For a group already present,
its identities and selected evidence must match the existing records exactly. Missing or duplicate
identities, a collision with another group, missing or hidden evidence fields, nonfinite numbers, or a
changed snapshot stops the step for review. An explicitly stored null matches the same readable null
in the incoming snapshot; it does not match an absent field or a known value. New groups can be
created normally.
The guard serializes guarded writes by group and identity, but it does not cover unguarded mappings
or independent writes. Review changed snapshots and reconcile their identities before retrying.
The scheduled freshness sweep leaves prediction mappings for an explicit run,
so it cannot silently bypass a pipeline guard. A direct manual materialization
does not apply the guard.

`lodge-model.json` declares how to start the model and what it exchanges:

```json
{
  "schema_version": 1,
  "entrypoint": ["python", "-m", "possessions"],
  "inputs": {"prediction": "video", "context": "datatable"},
  "outputs": {"predictions": {"format": "parquet"}}
}
```

A bundle can also offer evaluation and training by naming further entrypoints and declaring the inputs and outputs
they use:

```json
{
  "schema_version": 1,
  "entrypoint": ["python", "-m", "possessions"],
  "entrypoints": {"evaluate": ["python", "evaluate.py"], "train": ["python", "train.py"]},
  "inputs": {"prediction": "video", "evaluation": "video", "train": "video", "context": "datatable"},
  "outputs": {"predictions": {"format": "parquet"}, "metrics": {"format": "json"}}
}
```

The runner starts `entrypoint` with the Python interpreter configured for its label, adding
`--manifest <path> --out <dir>`. The manifest lists each input's local path, size, SHA-256, and (for video) duration,
plus the run's parameters. The model writes `<dir>/predictions.parquet` and may print JSON lines such as
`{"phase": "inference", "percent": 40, "message": "Tracking players"}` to report progress. Administrators connect a
machine under **Admin > Model compute** with **Connect a GPU machine**: a walkthrough names the machine, creates or
joins its GPU group, makes the group available to every project, and then shows the token once with a single install
command for the machine. When no GPU machine is available or online, Model Studio says so and links people who manage
model compute to that page.

## Run tracking and datasets

The **Tracking** tab charts every metric a run logged over its steps and compares up to eight runs side by side:
state, duration, cost, the parameters that differ, each metric's value at its last step, every run's reported final
metrics (including evaluation), and the table each run produced. The initial selection compares recent runs of the
same kind. **Not logged** means that run did not report the named metric; it is not a zero or a failed evaluation.
Use **Filter metrics** to find a score without discarding any stored results.

**Run setup** shows the admitted model version, input dataset names and row counts, and each table's **Frozen snapshot**.
Table links open the current table; the expanded snapshot ID identifies the exact transaction the run read.
**Metric source** identifies the version's scoring command and artifact hash when available. Draft runs identify
their saved source revision instead of attributing their scores to the unchanged base bundle. Metric definitions
and calculations belong to the model code, not the Tracking screen. **Succeeded** records completed execution;
approval separately checks the model's release policy.
Expand **Current approval requirements** to inspect the model's configured minimum and maximum scores. These are
the current release gates, not a claim that a past run passed approval.

A model reports a metric by printing a JSON line with a whole-number `step` and a `metrics` object, for example
`{"step": 12, "metrics": {"loss": 0.31, "possession_f1": 0.88}}`. The runner delivers the points while the run is
active, retries what it could not deliver, and delivers the last ones before it completes the run. A line it
cannot store (a bad name, a value that is not a finite number) is logged on the runner host. Any process with
`model.train` can also post points to `POST /api/model-runs/{run_id}/metrics` (up to 1,000 per request) while the
run has not ended. Logging the same metric and step again replaces its value. A run keeps at most 200,000 points;
a request that would exceed that is refused and stores nothing. Built-in tabular training reports the loss or score
curve of estimators that iterate (the neural network and gradient boosting) when the run finishes.

The **Datasets** tab lists every table the model declares or its runs read (training, evaluation, context, and
prediction inputs), which runs read which snapshot, and the tables its runs wrote with the model version that
produced each. Upload a CSV or spreadsheet, or add an existing project table, and give it a role. These are ordinary
tables: nothing is copied, removing a role keeps the table, and the lineage graph already links run outputs to their
inputs. Listing leaves out any table the viewer's audience does not admit.
### Evaluate and train on a runner

A version that declares `entrypoints.evaluate` can be evaluated on a runner before it is approved, and one that
declares `entrypoints.train` can be trained further. Each kind of run binds the input of its own name: `prediction` for
predictions, `evaluation` for an evaluation, `train` for training. Each may also bind the optional `context` table,
for example the labelled events an evaluation scores against. A version that does not declare a kind refuses that run
with the entrypoint to add.

The video model **New run** dialog requires a version choice unless the run was opened from a specific version or
saved draft. The dialog follows the selected version's declared input type. A bundle with
`inputs.evaluation: "datatable"` offers an **Evaluation dataset** selector; `inputs.train: "datatable"` offers a
**Training dataset** selector. Video inputs retain the video selector. A queued table run pins the selected table's
current saved transaction. A pipeline chooses these inputs in its model step and upstream data steps; changing a
dataset role under **Datasets** does not rewrite past runs or implicitly change a pipeline's configuration.

- **Evaluation** writes `<dir>/metrics.json`, a non-empty JSON object of finite numbers. The metrics are stored with
  the run and shown beside it. Approving a version on that evaluation checks them against the model's release policy
  (`metric_thresholds`), and the evaluation is kept as the version's approval evidence. A version Lodge trained also
  needs evaluation data that its training did not use (a different video or table snapshot).
- **Training** writes a complete new bundle, code and weights, as `<dir>/model-bundle.zip` or
  `<dir>/model-bundle.tar.gz`, and optionally `metrics.json`. The runner uploads it in 32 MiB parts and Lodge
  registers it under the same rules as an upload (safe archive, valid `lodge-model.json`, `MODEL_CARD.md`) as the
  model's next candidate version, linked to the training run. An invalid bundle fails the run with the reason.
- **Run output** is kept: the runner uploads the last 1 MiB of what the model printed as the run's log, including for
  failed and cancelled runs, and the run's console shows it (a long log says it was cut and where the full one is).

Running code that nobody approved on a runner is what approving it would allow, so starting an evaluation or training
run of a version that is not approved, or of the model's draft source, requires `model.release`.

### Edit and run code in Lodge

A video events model's **Code** tab edits its Python source in the browser and runs it on a GPU runner. It opens the source independently of run history; run output loads when the output panel is opened. The source is
a tree of text files (up to 500 files, 1 MiB each, 16 MiB in all) laid over a base version's bundle: the files the
editor can hold are editable, and the bundle's weights and other large or binary files stay as they are and are listed
locked.

- **Start** from a version (its bundle's text files) or from the template, a small working model that shows how an
  entrypoint reads the run manifest, reports progress, and writes predictions and metrics.
- **Save** writes a new immutable revision, so earlier revisions stay readable and a run or version names exactly the
  revision it used. A change made against an older revision than the current one is refused, so two editors cannot
  overwrite each other.
- **Run** evaluates or trains the saved source on a GPU runner. Lodge freezes the revision into the run and the runner
  lays those files over the extracted base bundle before starting, so trying an edit does not create a version. The run
  is judged by the draft's own `lodge-model.json`. A draft run evaluates or trains; predictions need a built version.
  The console under the editor follows the run's status, metrics, and printed output.
- **Save as version** packs the source over its base bundle and registers the result as the next candidate version,
  which is then evaluated and approved like an uploaded one. The base bundle is bounded by the same size limit as an
  upload. Starting from a version and saving as a version both read the whole bundle, so they run as the same kind of
  background job, with progress and **Stop**.

## Model development and cards

No-code development configures an approved built-in tabular strategy, validation folds, class balancing, and release
metric gates. Code development pins an immutable Azure ML code asset, environment version, and entrypoint and runs
only on an administrator-approved custom runner. The run dialog shows only compute profiles compatible with the
selected development mode; it also shows the maximum reservation, remaining monthly budget, concurrency state, and
runtime ceiling before submission.

Every model version has its own card, written when the version is created: an uploaded bundle's `MODEL_CARD.md`
(what the model does, how to run it, its inputs and outputs, how it was evaluated, known failure modes), or, for a
version Lodge trained, documentation generated from its training run. Intended uses, limitations, owners and the other
governance fields carry forward from the model's most recent card, so a reviewer edits what changed. A version cannot
be approved without a card. The card's documentation renders as the Technical Documentation section of its README.

Every model and model version has a model-card view. Saving creates an immutable revision containing the authored
summary, intended and excluded uses, limitations, ethical considerations, owners, risk, review state, notes, and tags,
plus a complete point-in-time snapshot of the model configuration, versions, runs, releases, deployments, hashes,
costs, and approval evidence. Approving a card requires `model.release`; ordinary card edits require `model.write` and
the project's content-write policy gates.

Portable model cards include a Hugging Face pipeline tag only when Lodge has a supported mapping for the recorded
task or model role. Other tasks retain their actual task name without a guessed pipeline tag. An inference input
contract does not establish training-data provenance, and an unspecified training procedure remains unspecified.

The built-in tabular runner handles mixed numeric and categorical data with a reproducible scikit-learn pipeline.
`training_spec.algorithm` selects the estimator; every algorithm supports classification and regression unless noted:

| `algorithm` | Estimator | Parameters (default) |
| --- | --- | --- |
| `random_forest` (used when `algorithm` is absent) | `RandomForestClassifier` / `RandomForestRegressor` | `n_estimators` 10-5000 (200), `max_depth`, `min_samples_leaf` (1), `class_weight` |
| `gradient_boosting` | `HistGradientBoostingClassifier` / `HistGradientBoostingRegressor` | `learning_rate` in (0, 1] (0.1), `max_iter` 1-10000 (100), `max_leaf_nodes` 2-4096 (31), `l2_regularization` >= 0 (0), `early_stopping` true, false or `"auto"` (`"auto"`: on above 10,000 rows) |
| `neural_network` | `MLPClassifier` / `MLPRegressor` | `hidden_layer_sizes` list of 1-5 widths 1-1024 (`[100]`), `alpha` >= 0 (0.0001), `max_iter` 1-10000 (500), `early_stopping` true or false (true) |
| `ridge` (regression) | `Ridge` | `alpha` > 0 (1.0) |
| `logistic_regression` (classification) | `LogisticRegression` | `C` > 0 (1.0) |

`random_seed` (42) seeds every algorithm. The model UI's strategy names resolve in the runner: `auto` trains
`gradient_boosting`, a strong default for tabular data that handles missing values, mixed feature scales, and
non-linear interactions without tuning; `linear` trains `ridge` for regression and `logistic_regression` for
classification. The model keeps the requested name, and each trained version records the requested strategy, the
resolved algorithm, and the parameters used as `training_summary`, shown in the model's version list and card.

Numeric features are median-imputed; `ridge`, `logistic_regression`, and `neural_network` also standardize them.
Categorical features are one-hot encoded, except for `gradient_boosting`, which splits on category codes natively:
a feature with more than 255 categories keeps its 254 most frequent and groups the rest into one, and a category unseen
in training is treated as missing. Classification models report `log_loss`, `roc_auc`, and `brier` (binary) and write per-class probability
columns in batch predictions. An unknown algorithm, an algorithm used for the wrong task type, or an out-of-range or
wrongly typed parameter fails the run with a named error. The built-in runner scores one stratified holdout
(`holdout_fraction`, default 0.2); it does not yet read the no-code validation-fold or class-balancing settings.

An administrator can register an `approved_custom` compute profile for a different immutable Azure ML code and
environment version. GPU profiles require that custom runner contract; the built-in CPU runner cannot consume a GPU
profile. Custom runners must emit Lodge's complete result manifest and content hashes, so approval, cost, artifact,
and lineage gates remain unchanged. Live deployment currently accepts only `builtin_tabular` versions. A custom
training artifact is executable code, so Lodge refuses to load it into the generic serving image; custom live serving
requires its own separately reviewed, digest-pinned serving image and is not admitted by this surface.

## Live inference

A live deployment uses an approved release and tenant-approved serving profile. Lodge creates an isolated Azure
Container App with a digest-pinned generic serving image, a dedicated read-only managed identity, Entra Easy Auth,
`minReplicas: 0`, and the profile's maximum replica count. A stopped deployment deletes the app resource while
retaining Lodge's deployment, telemetry, cost, and audit records.

Clients call Lodge, not the Container App. Lodge checks `model.infer`, project policy, export controls, deployment
state, row and byte limits, concurrency, per-minute and daily volume, per-request cost, and monthly budget before it
persists the complete request and invokes Azure. The response, telemetry, cold-start state, hashes, and accrued cost
are persisted before being returned. The `Idempotency-Key` header safely replays a completed request and rejects reuse
with different rows.

## Pipelines, applications, and operations

- A managed pipeline `model_predict` node sends a frozen Data Table transaction through batch prediction. Each
  (model version, input Data Table, branch) has one prediction Data Table: the first run creates it and every later run
  publishes a new snapshot transaction to it, recording the model run and model version on the transaction and its
  model and input lineage. Downstream nodes read that newest transaction. The node accepts an optional
  `compute_profile_id`, which must belong to the project's tenant.
- For a video events model the node can instead score a project video: set `prediction_video_id` (a fixed id, or a
  `$trigger` binding so each webhook delivery analyses one uploaded video) and optionally a context table with
  `context_datatable_id` or `context_upstream_node_key` (for example the play-by-play an upstream step fetched).
  The video is authorized as the pipeline's actor exactly as the runs API authorizes a caller, so a pipeline cannot
  send a video its actor may not read to a runner. A context table is accepted only alongside a video. Naming an
  upstream step in `upstream_node_key` or `context_upstream_node_key` also makes the model step wait for it.
- Every model step setting is editable in the pipeline step inspector. The model version is chosen from the project's
  approved versions by model name and version number. The compute is chosen from runtimes that model's catalog can
  use, the context from an earlier step, and the output mapping from the project's ontology mappings. Run
  `parameters` are named values, each a fixed text, number or yes/no, or a field of the webhook trigger's declared
  payload. A video can likewise be a fixed video or a trigger field. Add a model step from **Add step**
  (**Predict**).
- The prediction Data Table is a typed output like any other table: wire **Map into ontology** after the model step
  to apply the prediction table's ontology mapping, or **Publish video markers** to place timed predictions on the video.
- Each (model version, input) gets its own prediction table, and a table needs an active ontology mapping before
  **Map into ontology** projects it. Set `output_mapping_template_id` on the model step to an existing mapping (for
  example the one made for the first game's predictions). When a run produces a table with no active mapping for that
  entity type, Lodge approves the template's contract onto it, records `template_mapping_id`, and, when an earlier
  version of the same model predicted the same input under that template, declares `replaces_mapping_id` so the new
  version refreshes the same entities instead of creating duplicates. A template that does not fit the table (a
  missing identity column, say) fails the step with the reason. The template is checked when the pipeline is saved
  and again before any compute is spent.
- `parameters` passes an object to the model as its run parameters, which a self-hosted runner writes into the
  manifest the model reads. Values may be `$trigger` bindings, so one pipeline run per uploaded game can tell the
  model which game it is, for example `{"game_id": {"$trigger": "espn_event_id"}}`. Run parameters, from a pipeline or the runs
  API, must be plain JSON under 16 KB. `managed_pipeline_run_node_id` is reserved for the pipeline.
- A completed provider job whose output cannot be finalized (malformed result, constraint violation) fails the model
  run with `model_finalization_failed`; only provider and transient storage failures keep retrying.
- App Workspaces can call `infer_model`. Mutating app capabilities require `app.write`; the caller must also hold
  `model.infer`, and the ordinary inference policy and evidence path still applies.
- Ontology operation types can use the worker-backed `model_inference` adapter. Its explicit input mapping reads only
  named target properties or operation parameters. Its output mapping writes `prediction` or `probabilities` through
  the operation authority, marking, approval, provenance, state-transition, progress, cancellation, and audit paths.
- Pipelines invoke the operation instead of calling a deployment directly, preserving human approval policy and
  the operational object's decision history.

Each project has one Models workspace that opens as a normal chat workspace tab and restores only its workbench state,
such as the selected model or an in-progress creation view. Individual models never become workspace tabs. The
`infer_model` tool remains discoverable from every agent workbench so other workflows can consume ready deployments
without opening Models first. The tool still performs the ordinary project, deployment, schema, quota, budget,
idempotency, evidence, and cost checks. Runs, versions, releases, capacity, deployments, telemetry, and terminal
errors remain authoritative in their durable model tables rather than being copied into conversation state.

## Cost and capacity behavior

Training admission reserves the profile's worst-case instance cost. A self-hosted run reserves the profile's declared
hourly rate for its maximum runtime and records the declared rate from the first progress report to completion as its
actual cost; no cloud bill is queried. Completion records runtime resource telemetry and
reconciles delayed Azure Cost Management charges. Live serving records per-request accrued cost from the approved rate
card and separately reconciles provider-billed deployment cost. Budget and concurrency checks aggregate across every
deployment or run in the policy scope, so creating another deployment cannot evade a project or tenant limit.

`GET /api/projects/{project_id}/model-compute-capacity` answers HTTP 409 with the code `model_compute_not_configured`
when no enabled compute policy covers the project; Model Studio shows that as "not set up" rather than an error.

Deployment telemetry resolves the admitted serving profile so operators can
see its provider workload, CPU, memory, region, and scale range. A zero local
rate-card estimate is not presented as zero billed cost: active deployments
show that an estimate is unavailable, stopped deployments show pending Azure
reconciliation, and `$0.00` appears only when Azure returns an actual zero bill.

Scale-to-zero removes idle execution compute, not every Azure charge. Azure ML workspace dependencies, Container Apps
environment and logging, registry, storage, network, monitoring, and retained artifacts may still incur charges.

## Permissions

`model.read`, `model.write`, `model.train`, `model.release`, and `model.infer` separate discovery, configuration,
execution, promotion/deployment, and inference. Uploading a model bundle, editing its source, and building a version
from it require `model.train` (and read access to an uploaded file); approving a version requires `model.release`, as
does running unapproved code or a draft on a runner. Tenant compute and serving profiles and self-hosted runners
require `tenant.model_compute.manage`. Project IRB, export-control, branch, tenant, and asset policy gates remain in force.
