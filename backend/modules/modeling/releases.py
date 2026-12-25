"""Independent evaluation gates, approval, and atomic release channels."""

from __future__ import annotations

import hashlib
import json
import uuid
from typing import Any

from sqlmodel import Session, col, select

from backend.models.base import utcnow
from backend.models.modeling.lifecycle import (
    ModelAsset,
    ModelRelease,
    ModelRun,
    ModelRunStatus,
    ModelVersion,
    ModelVersionSource,
    ModelVersionState,
)
from backend.modules.events import build_domain_event, publish_and_persist
from backend.modules.modeling.cards import version_has_card
from backend.modules.modeling.errors import ModelAdmissionError
from backend.modules.modeling.snapshot_access import require_run, require_version
from backend.modules.object_storage import (
    ObjectStorageError,
    get_object_storage,
    project_storage_scope,
)


def _result_manifest(run: ModelRun) -> dict[str, Any]:
    if run.result_manifest_key is None or run.result_manifest_sha256 is None:
        raise ModelAdmissionError(
            "evaluation_evidence_missing",
            "Evaluation completed without a durable result manifest",
            status_code=409,
        )
    # The run row owns its evidence. A system administrator acting without a
    # tenant header has no ambient storage scope, so bind the run's own.
    try:
        with project_storage_scope(run.tenant_id, run.project_id):
            payload = get_object_storage().get(run.result_manifest_key)
    except ObjectStorageError as exc:
        raise ModelAdmissionError(
            "evaluation_evidence_unavailable",
            "The evaluation result manifest could not be read",
            status_code=503,
        ) from exc
    if hashlib.sha256(payload).hexdigest() != run.result_manifest_sha256:
        raise ModelAdmissionError(
            "evaluation_evidence_corrupt",
            "Evaluation result manifest failed its stored content hash",
            status_code=409,
        )
    value = json.loads(payload)
    if not isinstance(value, dict):
        raise ModelAdmissionError(
            "evaluation_evidence_invalid",
            "Evaluation result manifest is invalid",
            status_code=409,
        )
    return value


def _check_metric_thresholds(
    *,
    policy: dict[str, Any],
    metrics: dict[str, Any],
) -> None:
    thresholds = policy.get("metric_thresholds", {})
    if not isinstance(thresholds, dict):
        raise ModelAdmissionError(
            "release_policy_invalid",
            "release_policy.metric_thresholds must be an object",
            status_code=409,
        )
    failures: list[str] = []
    for metric, rule in thresholds.items():
        if not isinstance(rule, dict) or metric not in metrics:
            failures.append(f"{metric}: missing metric or invalid rule")
            continue
        try:
            value = float(metrics[metric])
        except (TypeError, ValueError):
            failures.append(f"{metric}: non-numeric metric")
            continue
        if "min" in rule and value < float(rule["min"]):
            failures.append(f"{metric}: {value} is below {rule['min']}")
        if "max" in rule and value > float(rule["max"]):
            failures.append(f"{metric}: {value} is above {rule['max']}")
    if failures:
        raise ModelAdmissionError(
            "release_policy_failed",
            "Independent evaluation failed release policy: " + "; ".join(failures),
            status_code=409,
        )


def _data_identities(run: ModelRun) -> set[str]:
    """The immutable data a run read: a table snapshot or a video, per binding."""

    return {
        f"video:{row['video_id']}"
        if row.get("kind") == "video"
        else f"table:{row['transaction_id']}"
        for row in run.input_bindings
        if row.get("role") in {"train", "evaluation"}
    }


def _passing_evaluation(
    session: Session,
    *,
    model: ModelAsset,
    version: ModelVersion,
    evaluation_run_id: uuid.UUID | None,
) -> tuple[ModelRun, dict[str, Any]]:
    """The successful evaluation of this version, its metrics, and the release policy verdict."""

    evaluation = session.get(ModelRun, evaluation_run_id) if evaluation_run_id is not None else None
    if (
        evaluation is None
        or evaluation.model_id != model.id
        or evaluation.project_branch_id != model.project_branch_id
        or evaluation.run_kind != "evaluate"
        or evaluation.status != ModelRunStatus.SUCCEEDED.value
        or evaluation.source_model_version_id != version.id
    ):
        raise ModelAdmissionError(
            "independent_evaluation_required",
            "Approval requires a successful independent evaluation of this version",
            status_code=409,
        )
    if evaluation.source_draft_revision is not None:
        raise ModelAdmissionError(
            "draft_evaluation_not_evidence",
            "That evaluation ran draft source laid over this version, not the version itself. "
            "Build the draft into a version and evaluate that version.",
            status_code=409,
        )
    training_run = (
        session.get(ModelRun, version.training_run_id)
        if version.training_run_id is not None
        else None
    )
    if training_run is not None and _data_identities(training_run) & _data_identities(evaluation):
        raise ModelAdmissionError(
            "evaluation_data_not_independent",
            "Evaluation must use data not used by training",
            status_code=409,
        )
    require_run(session, evaluation)
    if training_run is not None:
        require_run(session, training_run)
    metrics = _result_manifest(evaluation).get("metrics")
    if not isinstance(metrics, dict):
        raise ModelAdmissionError(
            "evaluation_metrics_missing",
            "Evaluation result does not contain complete metrics",
            status_code=409,
        )
    _check_metric_thresholds(policy=model.release_policy, metrics=metrics)
    return evaluation, metrics


def _approve_uploaded_artifact(
    session: Session,
    *,
    model: ModelAsset,
    version: ModelVersion,
    evaluation_run_id: uuid.UUID | None,
    note: str | None,
    actor_id: uuid.UUID,
) -> ModelVersion:
    """Approve a pretrained bundle on its evaluation, or on an approver's recorded judgement.

    A bundle trained outside Lodge may have been evaluated on a runner, which gives approval
    evidence it can check against the release policy. Without one, the person with release
    authority states why it is fit to run. Either way the approver and time are kept on the
    version and in the approval event.
    """

    if version.state == ModelVersionState.APPROVED.value:
        raise ModelAdmissionError(
            "model_version_already_approved",
            "This model version is already approved",
            status_code=409,
        )
    evaluation: ModelRun | None = None
    metrics: dict[str, Any] | None = None
    if evaluation_run_id is not None:
        evaluation, metrics = _passing_evaluation(
            session, model=model, version=version, evaluation_run_id=evaluation_run_id
        )
    elif note is None:
        raise ModelAdmissionError(
            "approval_note_required",
            "Approving an uploaded model bundle without an evaluation requires a note saying "
            "why it is fit to run",
        )
    if note is None and evaluation is not None:
        # An uploaded version's approval always records its reason.
        note = f"Approved on evaluation run {evaluation.id}; its metrics meet the release policy."
    return _mark_approved(
        session,
        model=model,
        version=version,
        evaluation=evaluation,
        metrics=metrics,
        note=note,
        actor_id=actor_id,
    )


def _mark_approved(
    session: Session,
    *,
    model: ModelAsset,
    version: ModelVersion,
    evaluation: ModelRun | None,
    metrics: dict[str, Any] | None,
    note: str | None,
    actor_id: uuid.UUID,
) -> ModelVersion:
    version.state = ModelVersionState.APPROVED.value
    version.approved_by = actor_id
    version.approved_at = utcnow()
    version.approval_note = note
    if evaluation is not None:
        version.approval_evaluation_run_id = evaluation.id
    session.add(version)
    payload: dict[str, Any] = {
        "model_version_id": str(version.id),
        "source_kind": version.source_kind,
        "artifact_sha256": version.artifact_sha256,
    }
    if note is not None:
        payload["approval_note"] = note
    if evaluation is not None:
        payload.update(
            evaluation_run_id=str(evaluation.id),
            evaluation_result_sha256=evaluation.result_manifest_sha256,
            metrics=metrics,
        )
    publish_and_persist(
        session,
        build_domain_event(
            "model.version.approved",
            actor_id=actor_id,
            asset_kind="model",
            asset_id=model.id,
            project_id=model.project_id,
            tenant_id=model.tenant_id,
            payload=payload,
        ),
    )
    return version


def approve_model_version(
    session: Session,
    *,
    model: ModelAsset,
    version_id: uuid.UUID,
    evaluation_run_id: uuid.UUID | None,
    actor_id: uuid.UUID,
    note: str | None = None,
) -> ModelVersion:
    version = session.exec(
        select(ModelVersion).where(ModelVersion.id == version_id).with_for_update()
    ).one_or_none()
    if (
        version is None
        or version.model_id != model.id
        or version.project_branch_id != model.project_branch_id
    ):
        raise ModelAdmissionError(
            "model_version_not_found", "Model version not found", status_code=404
        )
    require_version(session, version)
    if version.state == ModelVersionState.RETIRED.value:
        raise ModelAdmissionError(
            "model_version_retired", "A retired model version cannot be approved", status_code=409
        )
    if not version_has_card(session, model=model, version=version):
        raise ModelAdmissionError(
            "model_card_required",
            f"Version {version.version} has no model card. Write its card (what it does, how to "
            "run it, inputs and outputs, evaluation, failure modes) before approving it.",
            status_code=409,
        )
    if version.source_kind == ModelVersionSource.UPLOADED_ARTIFACT.value:
        return _approve_uploaded_artifact(
            session,
            model=model,
            version=version,
            evaluation_run_id=evaluation_run_id,
            note=note,
            actor_id=actor_id,
        )
    evaluation, metrics = _passing_evaluation(
        session, model=model, version=version, evaluation_run_id=evaluation_run_id
    )
    return _mark_approved(
        session,
        model=model,
        version=version,
        evaluation=evaluation,
        metrics=metrics,
        note=note,
        actor_id=actor_id,
    )


def release_model_version(
    session: Session,
    *,
    model: ModelAsset,
    version_id: uuid.UUID,
    channel: str,
    actor_id: uuid.UUID,
) -> ModelRelease:
    version = session.get(ModelVersion, version_id)
    if (
        version is None
        or version.model_id != model.id
        or version.project_branch_id != model.project_branch_id
    ):
        raise ModelAdmissionError(
            "model_version_not_found", "Model version not found", status_code=404
        )
    require_version(session, version)
    if version.state != ModelVersionState.APPROVED.value:
        raise ModelAdmissionError(
            "model_version_not_approved",
            "Only an approved model version can be released",
            status_code=409,
        )
    now = utcnow()
    active = session.exec(
        select(ModelRelease)
        .where(
            ModelRelease.model_id == model.id,
            ModelRelease.channel == channel,
            col(ModelRelease.superseded_at).is_(None),
        )
        .with_for_update()
    ).one_or_none()
    if active is not None and active.model_version_id == version.id:
        return active
    if active is not None:
        active.superseded_at = now
        session.add(active)
    release = ModelRelease(
        tenant_id=model.tenant_id,
        project_id=model.project_id,
        project_branch_id=model.project_branch_id,
        model_id=model.id,
        model_version_id=version.id,
        channel=channel,
        released_by=actor_id,
        released_at=now,
    )
    session.add(release)
    session.flush()
    publish_and_persist(
        session,
        build_domain_event(
            "model.version.released",
            actor_id=actor_id,
            asset_kind="model",
            asset_id=model.id,
            project_id=model.project_id,
            tenant_id=model.tenant_id,
            payload={
                "model_version_id": str(version.id),
                "channel": channel,
                "superseded_release_id": str(active.id) if active else None,
            },
        ),
    )
    return release
