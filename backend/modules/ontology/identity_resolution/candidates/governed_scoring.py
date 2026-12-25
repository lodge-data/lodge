"""Run configured M3 batches through Model Workspace inference admission."""

from __future__ import annotations

import hashlib
import json
import logging
import time
import uuid
from collections.abc import Callable
from contextvars import copy_context
from dataclasses import dataclass
from functools import partial
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Any

from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from sqlmodel import Session

from backend.config import settings
from backend.core.clients.pool_headroom import spare_pool_connections
from backend.core.db import session as db_sessions
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import current_project_branch_id, selected_branch_scope
from backend.models.knowledge.identity_resolution import EntityResolutionContract
from backend.models.modeling.lifecycle import ModelVersion
from backend.models.modeling.serving import ModelDeployment, ModelInferencePolicy
from backend.modules.modeling import inference
from backend.modules.modeling.snapshot_access import require_version
from backend.modules.object_storage import get_object_storage, project_storage_scope
from backend.modules.ontology.identity_resolution.candidates.model_cold_start import (
    COLD_START_ATTEMPTS,
    ModelColdStartGate,
)
from backend.modules.ontology.identity_resolution.candidates.scorer_config import (
    validate_scorer_metadata,
)
from backend.modules.ontology.identity_resolution.scorer_delegation import (
    delegated_scorer_session,
    scorer_requester,
)
from backend.modules.ontology.identity_resolution.scoring_models import (
    validate_resolution_model_selection,
)
from backend.modules.ontology.identity_resolution.types import AdjudicatorFailedError

if TYPE_CHECKING:
    from backend.modules.ontology.identity_resolution.runs.progress import ResolutionRunProgress

logger = logging.getLogger(__name__)

#: Admission refusals that clear on their own while the run waits: a slot frees
#: when an in-flight request finishes, and the per-minute window rolls forward.
#: Daily quota, budget, and compute-allowance refusals cannot clear within a
#: run, so they hold it at once.
BACKPRESSURE_CODES = frozenset({"inference_concurrency_exceeded", "inference_rate_exceeded"})
#: Twice the longest request timeout a serving profile allows (300 s): any
#: request holding a slot has finished or failed well before this, and a full
#: per-minute window rolls over many times. Still refused after this long, the
#: capacity is held by something that is not about to end.
ADMISSION_WAIT_SECONDS = 600.0
ADMISSION_BACKOFF_INITIAL_SECONDS = 1.0
ADMISSION_BACKOFF_MAX_SECONDS = 15.0
#: Connections each actor thread keeps free while its batches are in flight.
#: Admission, execution, and failure recording each keep a work session open
#: while ``serving_intents.serving_reader`` briefly opens a fresh reader on the
#: same pool to check the delegator's signed intent: the nested authorization
#: connection ``backend.workers.capacity`` reserves headroom for. One free
#: connection lets every waiting reader through in turn.
NESTED_READER_CONNECTIONS = 1
#: Seconds a configured M3 request may spend queued and running: the Azure
#: Container Apps ingress ends it at 240 s, less a margin.
INGRESS_REQUEST_BUDGET_SECONDS = 180
#: Pair text the T4 M3 profile scores per second
#: (docs/architecture/entity-resolution-runtime.md).
M3_PAIR_TEXT_BYTES_PER_SECOND = 1_000


def configured_batch_bytes(policy_concurrency: int) -> int:
    """Pair text per request so a full queue still finishes inside the ingress cap.

    The model server runs one request at a time, and the deployment's policy
    admits up to ``policy_concurrency`` at once across every run, so the last
    admitted request waits out all the others before its own.
    """

    budget = INGRESS_REQUEST_BUDGET_SECONDS * M3_PAIR_TEXT_BYTES_PER_SECOND
    return max(1, budget // max(1, policy_concurrency))


def configured_model_scoring_metadata(
    session: Session, *, contract: EntityResolutionContract
) -> dict[str, Any]:
    """Read hash-pinned calibration without waking a scale-to-zero GPU."""
    if contract.project_id is None:
        raise ValueError("configured M3 contract has no project")
    metadata = dict(contract.metadata_json or {})
    validate_resolution_model_selection(session, project_id=contract.project_id, metadata=metadata)
    version = session.get(ModelVersion, uuid.UUID(str(metadata["learned_scorer_model_version_id"])))
    deployment = session.get(
        ModelDeployment, uuid.UUID(str(metadata["learned_scorer_deployment_id"]))
    )
    assert version is not None and deployment is not None  # Governed selection validated both.

    require_version(session, version)

    from backend.modules.modeling.publication_calibration import published_calibration

    published = published_calibration(session, deployment, version)
    if published is not None:
        require_version(session, version)
        return validate_scorer_metadata(published, contract)

    def verified_json(key: str, digest: str) -> dict[str, Any]:
        payload = get_object_storage().get(key)
        if hashlib.sha256(payload).hexdigest() != digest:
            raise AdjudicatorFailedError(
                "configured M3 calibration evidence failed content verification"
            )
        value = json.loads(payload)
        if not isinstance(value, dict):
            raise AdjudicatorFailedError("configured M3 calibration evidence is not an object")
        return value

    with project_storage_scope(contract.tenant_id, contract.project_id):
        manifest = verified_json(version.manifest_key, version.manifest_sha256)
        files = manifest.get("files")
        if not isinstance(files, list) or not all(isinstance(row, dict) for row in files):
            raise AdjudicatorFailedError("configured M3 manifest has invalid artifact definitions")
        entries = [row for row in files if row.get("path") == "reranker_meta.json"]
        if len(entries) != 1:
            raise AdjudicatorFailedError(
                "configured M3 manifest needs exactly one calibration artifact"
            )
        entry = entries[0]
        model_meta = verified_json(
            str(PurePosixPath(version.artifact_key).parent / "reranker_meta.json"),
            str(entry["sha256"]),
        )
    public = {
        **model_meta,
        "model_id": manifest.get("model_id"),
        "model_meta_sha256": entry["sha256"],
        "deployment_manifest_sha256": deployment.serving_manifest_sha256,
    }
    require_version(session, version)
    return validate_scorer_metadata(public, contract)


@dataclass(frozen=True)
class GovernedBatchScorer:
    """Scores one batch of pairs through admission; ``max_in_flight`` bounds callers.

    Callers send one inference request per call, packed to ``batch_bytes`` of
    pair text (``scoring_backends._pack_batches``).

    ``max_in_flight`` is the smaller of the deployment's inference policy
    concurrency and this thread's share of the SQL pool the batches check out
    from, both read when the scorer was built. More batches than the policy
    allows only compete for slots it will refuse; more than the pool can serve
    queue for connections behind each other until the pool times out.
    """

    score: Callable[[list[list[str]]], list[dict[str, Any]]]
    max_in_flight: int
    batch_bytes: int

    def __call__(self, pairs: list[list[str]]) -> list[dict[str, Any]]:
        return self.score(pairs)


def _deployment_serving(session: Session, deployment_id: uuid.UUID) -> tuple[int, str]:
    """The policy's concurrent request quota and the model app's hostname."""
    deployment = session.get(ModelDeployment, deployment_id)
    policy = (
        session.get(ModelInferencePolicy, deployment.inference_policy_id)
        if deployment is not None
        else None
    )
    if deployment is None or policy is None or not policy.enabled:
        raise AdjudicatorFailedError(
            "The configured M3 deployment has no enabled inference policy; holding the run "
            "without falling back to another scorer"
        )
    return policy.max_concurrent_requests, deployment.provider_fqdn or ""


def _batch_pool_share(
    session: Session, *, tenant_id: uuid.UUID | None, requester: uuid.UUID
) -> int:
    """Batches this run may keep in flight without waiting on a SQL connection.

    Each batch thread holds one connection from the delegator's pool at a
    time for its work (admission, then each phase of ``execute_inference`` in
    turn), and the remote calls in between hold none. While that work session
    is open, the serving check borrows a second connection for a moment, so
    the run leaves ``NESTED_READER_CONNECTIONS`` of its share free: then the
    readers of batches waiting together pass through it one after another.
    Otherwise, with as many batches as pooled connections, each holds its work
    session waiting for a reader and the pool times out. Within that bound no batch waits for a
    connection longer than a serving check takes, so
    the pool's checkout timeout cannot fail a run however far an operator
    raises the policy's concurrency. Actor threads share the pool, so each
    takes an even share (``backend.workers.capacity``). The control pool the
    batches also use is a leaf: nothing waits on another checkout or lock
    while holding it, so its short holds only queue.
    """
    with tenant_scope(tenant_id), principal_scope(AccessPrincipal("user", str(requester))):
        # Batches run as the delegator, and the factory picks its pool by the
        # ambient principal. Binding a session opens no connection.
        with db_sessions.get_session() as probe:
            batch_engine = probe.get_bind().engine
    caller_on_pool = session.get_bind() is batch_engine
    spare = spare_pool_connections(
        batch_engine,
        caller_holds_connection=not caller_on_pool or session.in_transaction(),
    )
    per_thread = spare // max(1, int(settings.worker_threads))
    return max(1, per_thread - NESTED_READER_CONNECTIONS)


def _backpressure_hold(
    exc: inference.ModelInferenceError, *, waited: float, max_in_flight: int
) -> AdjudicatorFailedError:
    return AdjudicatorFailedError(
        f"Model Workspace kept refusing configured M3 inference for {waited:.0f} s: "
        f"{exc.message} ({exc.code}). This run keeps at most {max_in_flight} request(s) "
        "in flight, so other inference under the same policy is holding its capacity; "
        "holding the run without falling back to another scorer. Retry when that work "
        "finishes or raise the inference policy's limits"
    )


def configured_model_batch_scorer(
    session: Session,
    *,
    contract: EntityResolutionContract,
    model_identity: str,
    on_wait: Callable[[], None] | None = None,
    progress: ResolutionRunProgress | None = None,
) -> GovernedBatchScorer:
    """Capture the governed pin and its delegator; preserve scope in scorer pool threads.

    Inference is requested as the person whose signed receipt authorizes this
    exact contract version and M3 pin, never as the worker or whoever queued
    the run. Without a valid receipt the run holds before any pair is sent.

    Concurrency and per-minute refusals are backpressure: the batch waits with
    capped exponential backoff and is admitted again under the same idempotency
    key (a refusal persists nothing, so a later admission is the first one),
    for at most ``ADMISSION_WAIT_SECONDS``. ``on_wait`` runs before each sleep
    so a waiting run still observes an operator cancel. Every other refusal
    holds the run immediately with admission's own reason.

    A request the model app could not answer because no replica was serving
    (``MODEL_APP_UNAVAILABLE``: a scale-to-zero app still starting) waits for
    the app to report ready, showing "Starting M3" on the run's ``progress``
    meanwhile, then runs the batch again as a new request
    under a new key: the failed request stays on record, and admission never
    re-runs a key that already started. At most ``COLD_START_ATTEMPTS`` per
    batch, inside the gate's wait budget.
    """

    if contract.project_id is None:
        raise ValueError("configured M3 contract has no project")
    metadata = dict(contract.metadata_json or {})
    validate_resolution_model_selection(session, project_id=contract.project_id, metadata=metadata)
    requester = scorer_requester(contract)
    deployment_id = uuid.UUID(str(metadata["learned_scorer_deployment_id"]))
    policy_concurrency, fqdn = _deployment_serving(session, deployment_id)
    tenant_id, project_id = contract.tenant_id, contract.project_id
    branch_id = current_project_branch_id()
    max_in_flight = min(
        policy_concurrency,
        _batch_pool_share(session, tenant_id=tenant_id, requester=requester),
    )
    cold_start = ModelColdStartGate(
        fqdn,
        on_wait=on_wait,
        on_starting=(
            partial(progress.operation_start, "model_cold_start", label="Starting M3", unit="")
            if progress is not None
            else None
        ),
        on_ready=progress.operation_clear if progress is not None else None,
    )
    invocation_id = uuid.uuid4()
    contract_id = contract.id
    caller_context = copy_context()

    def score(pairs: list[list[str]]) -> list[dict[str, Any]]:
        return caller_context.copy().run(_score, pairs)

    def _admit(key: str, rows: list[dict[str, Any]]) -> inference.InferenceAdmission:
        # A work session, like any other admission caller: admission reserves
        # compute and meters its input upload on control sessions of their own,
        # and the resolution workers' control pool holds one connection. It is
        # governed as the delegator, whose live status is re-checked here for
        # every attempt.
        with delegated_scorer_session(requester, project_id=project_id) as admission_session:
            validate_resolution_model_selection(
                admission_session, project_id=project_id, metadata=metadata
            )
            admitted = inference.admit_inference(
                admission_session,
                deployment_id=deployment_id,
                actor_id=requester,
                idempotency_key=key,
                rows=rows,
            )
            admission_session.commit()
        return admitted

    def _admit_with_backpressure(
        key: str, rows: list[dict[str, Any]]
    ) -> inference.InferenceAdmission:
        started = time.monotonic()
        delay = ADMISSION_BACKOFF_INITIAL_SECONDS
        while True:
            try:
                return _admit(key, rows)
            except inference.ModelInferenceError as exc:
                if exc.code not in BACKPRESSURE_CODES:
                    raise
                waited = time.monotonic() - started
                if waited + delay > ADMISSION_WAIT_SECONDS:
                    raise _backpressure_hold(
                        exc, waited=waited, max_in_flight=max_in_flight
                    ) from exc
                logger.info(
                    "configured M3 admission refused (%s); retrying batch of %d in %.1fs",
                    exc.code,
                    len(rows),
                    delay,
                )
            except PoolTimeoutError as exc:
                # The checkout failed before admission committed, so nothing was
                # sent and the same key can be tried again. Leaving ``_admit``
                # also returned this batch's own connection and its lock on the
                # deployment, which the batches holding the pool may be waiting for.
                waited = time.monotonic() - started
                if waited + delay > ADMISSION_WAIT_SECONDS:
                    raise AdjudicatorFailedError(
                        f"Configured M3 inference waited {waited:.0f} s for a database "
                        "connection; holding the run without falling back to another scorer"
                    ) from exc
                logger.info(
                    "configured M3 admission found no free connection; "
                    "retrying batch of %d in %.1fs",
                    len(rows),
                    delay,
                )
            if on_wait is not None:
                on_wait()
            time.sleep(delay)
            delay = min(delay * 2, ADMISSION_BACKOFF_MAX_SECONDS)

    def _score(pairs: list[list[str]]) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for pair in pairs:
            if len(pair) not in (2, 3) or not all(isinstance(value, str) for value in pair):
                raise ValueError("M3 pairs require two texts and optional identity evidence")
            row = {"left_text": pair[0], "right_text": pair[1]}
            if len(pair) == 3:
                row["identity_evidence"] = pair[2]
            rows.append(row)
        identity = json.dumps(
            {"invocation_id": invocation_id.hex, "model_identity": model_identity, "rows": rows},
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        )
        key = f"resolution:{contract_id.hex}:" + hashlib.sha256(identity.encode()).hexdigest()
        with (
            tenant_scope(tenant_id),
            selected_branch_scope(branch_id),
            principal_scope(AccessPrincipal("user", str(requester))),
        ):
            attempt = 1
            while True:
                try:
                    admitted = _admit_with_backpressure(
                        key if attempt == 1 else f"{key}:attempt-{attempt}", rows
                    )
                except inference.ModelInferenceError as exc:
                    if exc.code == "inference_payload_limit" and len(pairs) > 1:
                        midpoint = len(pairs) // 2
                        return score(pairs[:midpoint]) + score(pairs[midpoint:])
                    raise AdjudicatorFailedError(
                        f"Model Workspace refused configured M3 inference: {exc.message} "
                        f"({exc.code}); holding the run without falling back to another scorer"
                    ) from exc
                if admitted.replay is not None:
                    result = admitted.replay
                    break
                try:
                    result = inference.execute_inference(admitted.request_id)
                    break
                except inference.ModelInferenceError as exc:
                    if (
                        exc.code != inference.MODEL_APP_UNAVAILABLE
                        or attempt >= COLD_START_ATTEMPTS
                    ):
                        raise
                    cold_start.wait_until_ready(exc.message)
                    attempt += 1
        if result.telemetry.get("governed_pair_schema") != "identity_evidence_v1":
            raise AdjudicatorFailedError(
                "configured M3 deployment needs an updated Model Workspace runtime "
                "that preserves pair identity evidence; holding the run"
            )
        return result.predictions

    return GovernedBatchScorer(
        score=score,
        max_in_flight=max_in_flight,
        batch_bytes=configured_batch_bytes(policy_concurrency),
    )
