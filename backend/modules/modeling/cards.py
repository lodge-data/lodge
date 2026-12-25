"""Model-card revisioning and reproducible lifecycle evidence capture."""

from __future__ import annotations

import hashlib
import json
import uuid
from typing import Any

from sqlalchemy import func
from sqlmodel import Session, col, select

from backend.models.base import utcnow
from backend.models.modeling.cards import ModelCardRevision
from backend.models.modeling.lifecycle import ModelAsset, ModelRelease, ModelRun, ModelVersion
from backend.models.modeling.serving import ModelDeployment
from backend.modules.events import build_domain_event, publish_and_persist
from backend.modules.modeling.card_contracts import ModelCardRead, ModelCardWrite
from backend.modules.modeling.history_admission import partition_history
from backend.modules.modeling.hugging_face_cards import render_hugging_face_card


class ModelCardError(ValueError):
    def __init__(self, code: str, message: str, *, status_code: int = 422) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


def _sha256(value: Any) -> str:
    payload = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _version_evidence(version: ModelVersion) -> dict[str, Any]:
    return {
        "id": str(version.id),
        "version": version.version,
        "state": version.state,
        "runtime_kind": version.runtime_kind,
        "source_kind": version.source_kind,
        "training_run_id": (str(version.training_run_id) if version.training_run_id else None),
        "artifact_sha256": version.artifact_sha256,
        "artifact_size_bytes": version.artifact_size_bytes,
        "manifest_sha256": version.manifest_sha256,
        "environment_lock_sha256": version.environment_lock_sha256,
        "metrics": version.metrics_summary,
        "training": version.training_summary,
        "approved_by": str(version.approved_by) if version.approved_by else None,
        "approval_evaluation_run_id": (
            str(version.approval_evaluation_run_id) if version.approval_evaluation_run_id else None
        ),
        "approved_at": version.approved_at.isoformat() if version.approved_at else None,
        "retired_at": version.retired_at.isoformat() if version.retired_at else None,
        "created_at": version.created_at.isoformat(),
    }


def _run_evidence(run: ModelRun) -> dict[str, Any]:
    return {
        "id": str(run.id),
        "kind": run.run_kind,
        "status": run.status,
        "phase": run.phase,
        "provider": run.provider,
        "provider_job_id": run.provider_job_id,
        "compute_profile_id": str(run.compute_profile_id),
        "requested_instances": run.requested_instances,
        "max_runtime_seconds": run.max_runtime_seconds,
        "input_bindings": run.input_bindings,
        "input_manifest_sha256": run.input_manifest_sha256,
        "result_manifest_sha256": run.result_manifest_sha256,
        "source_model_version_id": (
            str(run.source_model_version_id) if run.source_model_version_id else None
        ),
        "output_model_version_id": (
            str(run.output_model_version_id) if run.output_model_version_id else None
        ),
        "reserved_cost_microusd": run.reserved_cost_microusd,
        "accrued_cost_microusd": run.accrued_cost_microusd,
        "actual_cost_microusd": run.actual_cost_microusd,
        "cost_reconciliation_status": run.cost_reconciliation_status,
        "terminal_error_code": run.terminal_error_code,
        "admitted_at": run.admitted_at.isoformat(),
        "started_at": run.started_at.isoformat() if run.started_at else None,
        "completed_at": run.completed_at.isoformat() if run.completed_at else None,
    }


def capture_model_card_evidence(
    session: Session,
    *,
    model: ModelAsset,
    model_version_id: uuid.UUID | None,
) -> dict[str, Any]:
    """Capture complete lifecycle evidence for the selected model/card scope."""

    versions = list(
        session.exec(
            select(ModelVersion)
            .where(
                ModelVersion.model_id == model.id,
                ModelVersion.project_branch_id == model.project_branch_id,
            )
            .order_by(col(ModelVersion.version).asc())
        ).all()
    )
    selected_version = None
    if model_version_id is not None:
        selected_version = next((row for row in versions if row.id == model_version_id), None)
        if selected_version is None:
            raise ModelCardError(
                "model_version_not_found",
                "Model version not found",
                status_code=404,
            )

    runs = list(
        session.exec(
            select(ModelRun)
            .where(
                ModelRun.model_id == model.id,
                ModelRun.project_branch_id == model.project_branch_id,
            )
            .order_by(col(ModelRun.created_at).asc())
        ).all()
    )
    releases = list(
        session.exec(
            select(ModelRelease)
            .where(
                ModelRelease.model_id == model.id,
                ModelRelease.project_branch_id == model.project_branch_id,
            )
            .order_by(col(ModelRelease.released_at).asc())
        ).all()
    )
    deployments = list(
        session.exec(
            select(ModelDeployment)
            .where(
                ModelDeployment.model_id == model.id,
                ModelDeployment.project_branch_id == model.project_branch_id,
            )
            .order_by(col(ModelDeployment.created_at).asc())
        ).all()
    )
    if selected_version is not None:
        runs = [
            row
            for row in runs
            if row.source_model_version_id == selected_version.id
            or row.output_model_version_id == selected_version.id
            or row.id == selected_version.training_run_id
        ]
        releases = [row for row in releases if row.model_version_id == selected_version.id]
        deployments = [row for row in deployments if row.model_version_id == selected_version.id]
        versions = [selected_version]

    from backend.modules.modeling.snapshot_access import require_run, require_version

    version_history = partition_history(session, versions, require_version)
    run_history = partition_history(session, runs, require_run)
    evidence = {
        "schema": "lodge.model-card-evidence.v1",
        "captured_at": utcnow().isoformat(),
        "model": {
            "id": str(model.id),
            "project_id": str(model.project_id),
            "name": model.name,
            "task_type": model.task_type,
            "target_column": model.target_column,
            "entity_key_column": model.entity_key_column,
            "event_time_column": model.event_time_column,
            "config_version": model.config_version,
            "input_schema": model.input_schema,
            "output_schema": model.output_schema,
            "training_spec": model.training_spec,
            "training_spec_sha256": _sha256(model.training_spec),
            "release_policy": model.release_policy,
            "release_policy_sha256": _sha256(model.release_policy),
        },
        "versions": [_version_evidence(row) for row in version_history.kept],
        "runs": [_run_evidence(row) for row in run_history.kept],
        "releases": [
            {
                "id": str(row.id),
                "model_version_id": str(row.model_version_id),
                "channel": row.channel,
                "released_by": str(row.released_by),
                "released_at": row.released_at.isoformat(),
                "superseded_at": row.superseded_at.isoformat() if row.superseded_at else None,
            }
            for row in releases
        ],
        "deployments": [
            {
                "id": str(row.id),
                "model_version_id": str(row.model_version_id),
                "channel": row.channel,
                "status": row.status,
                "provider": row.provider,
                "region": row.region,
                "min_replicas": row.min_replicas,
                "max_replicas": row.max_replicas,
                "accrued_cost_microusd": row.accrued_cost_microusd,
                "actual_cost_microusd": row.actual_cost_microusd,
                "cost_reconciliation_status": row.cost_reconciliation_status,
                "provisioned_at": row.provisioned_at.isoformat() if row.provisioned_at else None,
                "stopped_at": row.stopped_at.isoformat() if row.stopped_at else None,
            }
            for row in deployments
        ],
    }
    if version_history.withheld or run_history.withheld:
        evidence["withheld"] = {
            "versions": len(version_history.withheld),
            "runs": len(run_history.withheld),
        }
    return evidence


def read_model_card(session: Session, revision: ModelCardRevision) -> ModelCardRead:
    from backend.modules.modeling.card_access import readable_card_evidence

    evidence = readable_card_evidence(session, revision)
    metadata, readme = render_hugging_face_card(
        evidence=evidence,
        summary=revision.summary,
        intended_uses=revision.intended_uses,
        out_of_scope_uses=revision.out_of_scope_uses,
        limitations=revision.limitations,
        ethical_considerations=revision.ethical_considerations,
        owners=revision.owners,
        tags=revision.tags,
        review_status=revision.review_status,
        risk_rating=revision.risk_rating,
        revision=revision.revision,
        documentation_markdown=revision.documentation_markdown,
    )
    return ModelCardRead.model_validate(
        {
            **revision.model_dump(),
            "evidence_snapshot": evidence,
            "hf_metadata": metadata,
            "readme_markdown": readme,
        }
    )


def latest_model_card(
    session: Session,
    *,
    model: ModelAsset,
    model_version_id: uuid.UUID | None,
) -> ModelCardRead:
    statement = select(ModelCardRevision).where(
        ModelCardRevision.model_id == model.id,
        ModelCardRevision.project_branch_id == model.project_branch_id,
    )
    if model_version_id is not None:
        statement = statement.where(ModelCardRevision.model_version_id == model_version_id)
    latest = session.exec(
        statement.order_by(col(ModelCardRevision.created_at).desc()).limit(1)
    ).one_or_none()
    if latest is not None:
        return read_model_card(session, latest)
    evidence = capture_model_card_evidence(
        session,
        model=model,
        model_version_id=model_version_id,
    )
    summary = model.description or f"Governed {model.task_type} model for {model.target_column}."
    metadata, readme = render_hugging_face_card(
        evidence=evidence,
        summary=summary,
        intended_uses=[],
        out_of_scope_uses=[],
        limitations=[],
        ethical_considerations=[],
        owners=[],
        tags=[],
        review_status="draft",
        risk_rating="medium",
        revision=0,
    )
    return ModelCardRead(
        id=None,
        model_id=model.id,
        model_version_id=model_version_id,
        project_id=model.project_id,
        project_branch_id=model.project_branch_id,
        revision=0,
        review_status="draft",
        risk_rating="medium",
        summary=summary,
        intended_uses=[],
        out_of_scope_uses=[],
        limitations=[],
        ethical_considerations=[],
        owners=[],
        review_notes=None,
        tags=[],
        evidence_snapshot=evidence,
        hf_metadata=metadata,
        readme_markdown=readme,
        created_by=None,
        approved_by=None,
        approved_at=None,
        created_at=None,
        updated_at=None,
    )


def list_model_cards(session: Session, *, model: ModelAsset) -> list[ModelCardRead]:
    rows = session.exec(
        select(ModelCardRevision)
        .where(
            ModelCardRevision.model_id == model.id,
            ModelCardRevision.project_branch_id == model.project_branch_id,
        )
        .order_by(col(ModelCardRevision.created_at).desc())
    ).all()
    return [read_model_card(session, row) for row in rows]


def create_model_card_revision(
    session: Session,
    *,
    model: ModelAsset,
    actor_id: uuid.UUID,
    body: ModelCardWrite,
) -> ModelCardRevision:
    # Revision numbers are scoped to one model/version pair. Serializing on the
    # owning model prevents concurrent authors from choosing the same number.
    session.exec(select(ModelAsset.id).where(ModelAsset.id == model.id).with_for_update()).one()
    evidence = capture_model_card_evidence(
        session,
        model=model,
        model_version_id=body.model_version_id,
    )
    current_revision = session.exec(
        select(func.max(ModelCardRevision.revision)).where(
            ModelCardRevision.model_id == model.id,
            ModelCardRevision.model_version_id == body.model_version_id,
            ModelCardRevision.project_branch_id == model.project_branch_id,
        )
    ).one()
    approved = body.review_status == "approved"
    row = ModelCardRevision(
        tenant_id=model.tenant_id,
        project_id=model.project_id,
        project_branch_id=model.project_branch_id,
        model_id=model.id,
        revision=(current_revision or 0) + 1,
        evidence_snapshot=evidence,
        created_by=actor_id,
        approved_by=actor_id if approved else None,
        approved_at=utcnow() if approved else None,
        **body.model_dump(),
    )
    session.add(row)
    session.flush()
    publish_and_persist(
        session,
        build_domain_event(
            "model.card.revised",
            actor_id=actor_id,
            asset_kind="model",
            asset_id=model.id,
            project_id=model.project_id,
            tenant_id=model.tenant_id,
            payload={
                "card_revision_id": str(row.id),
                "revision": row.revision,
                "model_version_id": str(body.model_version_id) if body.model_version_id else None,
                "review_status": body.review_status,
                "evidence_sha256": _sha256(evidence),
            },
        ),
    )
    return row


#: Governance fields a new version's card inherits from the model's latest card. Everything else
#: (summary, documentation, review state) describes the version itself.
_CARRIED_FIELDS = (
    "risk_rating",
    "intended_uses",
    "out_of_scope_uses",
    "limitations",
    "ethical_considerations",
    "owners",
    "tags",
)


def _card_summary(documentation: str) -> str:
    """The first prose paragraph of a card document (headings, lists and code skipped)."""
    for block in documentation.split("\n\n"):
        text = block.strip()
        if text and not text.startswith(("#", "-", "*", "|", "```", ">", "<")):
            return " ".join(text.split())[:2_000]
    first = next((line for line in documentation.splitlines() if line.strip()), "")
    return first.lstrip("# ").strip()[:2_000] or "Model version"


def create_version_card(
    session: Session,
    *,
    model: ModelAsset,
    version: ModelVersion,
    actor_id: uuid.UUID,
    documentation_markdown: str,
) -> ModelCardRevision:
    """The card a new version is born with: its documentation, and the model's governance fields.

    Intended uses, limitations, owners and the rest carry forward from the model's most recent card
    so a reviewer edits what changed rather than starting over. It starts as a draft.
    """
    previous = session.exec(
        select(ModelCardRevision)
        .where(
            ModelCardRevision.model_id == model.id,
            ModelCardRevision.project_branch_id == model.project_branch_id,
        )
        .order_by(col(ModelCardRevision.created_at).desc())
        .limit(1)
    ).one_or_none()
    if previous is not None:
        from backend.modules.modeling.card_access import require_card

        # Only the previous card's governance text carries forward, never its evidence.
        require_card(session, previous, withhold_unverifiable=True)
    carried = (
        {field: getattr(previous, field) for field in _CARRIED_FIELDS}
        if previous is not None
        else {}
    )
    body = ModelCardWrite(
        model_version_id=version.id,
        review_status="draft",
        summary=_card_summary(documentation_markdown),
        documentation_markdown=documentation_markdown,
        review_notes=(
            f"Written at registration of version {version.version}"
            + (
                f"; governance fields carried forward from card revision {previous.id}."
                if previous
                else "."
            )
        ),
        **carried,
    )
    return create_model_card_revision(session, model=model, actor_id=actor_id, body=body)


def version_has_card(session: Session, *, model: ModelAsset, version: ModelVersion) -> bool:
    return (
        session.exec(
            select(ModelCardRevision.id)
            .where(
                ModelCardRevision.model_id == model.id,
                ModelCardRevision.model_version_id == version.id,
                ModelCardRevision.project_branch_id == model.project_branch_id,
            )
            .limit(1)
        ).first()
        is not None
    )


__all__ = [
    "ModelCardError",
    "create_version_card",
    "version_has_card",
    "capture_model_card_evidence",
    "create_model_card_revision",
    "latest_model_card",
    "list_model_cards",
    "read_model_card",
]
