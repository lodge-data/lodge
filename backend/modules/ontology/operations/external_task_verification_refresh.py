"""Current-state refresh checks for persisted engineering verification evidence."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlmodel import Session, col, select

from backend.models.file_asset import FileAsset
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.models.knowledge.site_models import SiteModelVersion
from backend.modules.ontology.operations.external_task_verification import (
    VERIFICATION_ASSESSMENT_SCHEMA,
    requirement_revision_sha256,
)

VERIFICATION_REFRESH_SCHEMA = "lodge.engineering-verification-refresh.v1"


def verification_subject_entity_ids(
    run: OntologyOperationRun,
) -> tuple[set[uuid.UUID], bool]:
    """Return assessment requirement IDs and whether its persisted shape is valid."""

    result = run.result if isinstance(run.result, dict) else {}
    resource_task = result.get("resource_task")
    external = resource_task.get("external_task") if isinstance(resource_task, dict) else None
    raw_assessment = external.get("verification_assessment") if isinstance(external, dict) else None
    if raw_assessment is None:
        return set(), True
    assessment = _assessment(run)
    if assessment is None:
        return set(), False
    criteria = assessment.get("criteria")
    if not isinstance(criteria, list):
        return set(), False
    ids: set[uuid.UUID] = set()
    for row in criteria:
        requirement = row.get("requirement") if isinstance(row, dict) else None
        if not isinstance(requirement, dict):
            return set(), False
        try:
            ids.add(uuid.UUID(str(requirement.get("entity_id"))))
        except (TypeError, ValueError, AttributeError):
            return set(), False
        hazards = row.get("hazards", [])
        if not isinstance(hazards, list):
            return set(), False
        for hazard in hazards:
            if not isinstance(hazard, dict):
                return set(), False
            try:
                ids.add(uuid.UUID(str(hazard.get("entity_id"))))
            except (TypeError, ValueError, AttributeError):
                return set(), False
    return ids, True


def verification_refresh_statuses(
    session: Session,
    runs: list[OntologyOperationRun],
    *,
    entities_by_id: dict[uuid.UUID, Entity],
    checked_at: datetime | None = None,
    withheld_ids: set[uuid.UUID] | None = None,
) -> dict[uuid.UUID, dict[str, Any]]:
    """Batch-check revision, model, evidence, and time invalidation triggers."""

    from backend.modules.assets.types import AssetKind
    from backend.modules.ontology.operations.protected_values import withheld_record_ids
    from backend.workers.access_context import system_access_active

    assessments = {
        run.id: value
        for run in runs
        if verification_subject_entity_ids(run)[1] and (value := _assessment(run)) is not None
    }
    if not assessments:
        return {}
    withheld = (
        withheld_ids
        if withheld_ids is not None
        else set()
        if system_access_active()
        else withheld_record_ids(session, AssetKind.ENTITY, list(entities_by_id))
    )
    entities_by_id = {key: value for key, value in entities_by_id.items() if key not in withheld}
    now = checked_at or datetime.now(timezone.utc)
    model_ids: set[uuid.UUID] = set()
    file_ids: set[uuid.UUID] = set()
    for assessment in assessments.values():
        model_id = _uuid((assessment.get("basis") or {}).get("site_model_id"))
        if model_id is not None:
            model_ids.add(model_id)
        for criterion in assessment.get("criteria", []):
            evidence = criterion.get("evidence") if isinstance(criterion, dict) else None
            file_id = _uuid(evidence.get("file_id") if isinstance(evidence, dict) else None)
            if file_id is not None:
                file_ids.add(file_id)
    models = (
        {
            row.id: row
            for row in session.exec(
                select(SiteModelVersion).where(col(SiteModelVersion.id).in_(model_ids))
            ).all()
        }
        if model_ids
        else {}
    )
    files = (
        {
            row.id: row
            for row in session.exec(select(FileAsset).where(col(FileAsset.id).in_(file_ids))).all()
        }
        if file_ids
        else {}
    )
    facility_ids = {model.facility_entity_id for model in models.values()}
    active_models = (
        list(
            session.exec(
                select(SiteModelVersion).where(
                    col(SiteModelVersion.facility_entity_id).in_(facility_ids),
                    SiteModelVersion.status == "ready",
                    col(SiteModelVersion.activated_at).is_not(None),
                )
            ).all()
        )
        if facility_ids
        else []
    )
    latest_by_scope: dict[tuple[object, ...], SiteModelVersion] = {}
    for model in active_models:
        key = (
            model.tenant_id,
            model.project_id,
            model.project_branch_id,
            model.facility_entity_id,
        )
        existing = latest_by_scope.get(key)
        if existing is None or (model.activated_at, model.id) > (
            existing.activated_at,
            existing.id,
        ):
            latest_by_scope[key] = model
    return {
        run.id: _refresh_status(
            session=session,
            assessment=assessments[run.id],
            run=run,
            entities_by_id=entities_by_id,
            models=models,
            files=files,
            latest_by_scope=latest_by_scope,
            now=now,
        )
        for run in runs
        if run.id in assessments
    }


def _refresh_status(
    *,
    session: Session,
    assessment: dict[str, Any],
    run: OntologyOperationRun,
    entities_by_id: dict[uuid.UUID, Entity],
    models: dict[uuid.UUID, SiteModelVersion],
    files: dict[uuid.UUID, FileAsset],
    latest_by_scope: dict[tuple[object, ...], SiteModelVersion],
    now: datetime,
) -> dict[str, Any]:
    reasons: list[dict[str, str]] = []
    raw_basis = assessment.get("basis")
    basis = raw_basis if isinstance(raw_basis, dict) else {}
    model_id = _uuid(basis.get("site_model_id"))
    model = models.get(model_id) if model_id is not None else None
    if (
        model is None
        or model.project_id != run.project_id
        or model.tenant_id != run.tenant_id
        or model.project_branch_id != run.project_branch_id
    ):
        reason = {"reason": "site_model_unavailable"}
        if model_id is not None:
            reason["site_model_id"] = str(model_id)
        reasons.append(reason)
    else:
        key = (
            model.tenant_id,
            model.project_id,
            model.project_branch_id,
            model.facility_entity_id,
        )
        current = latest_by_scope.get(key)
        if current is not None and current.id != model.id:
            reasons.append(
                {
                    "reason": "site_model_superseded",
                    "current_site_model_id": str(current.id),
                }
            )
    captured_at = _datetime(basis.get("world_snapshot_captured_at"))
    for criterion in assessment.get("criteria", []):
        if not isinstance(criterion, dict):
            continue
        criterion_id = str(criterion.get("criterion_id") or "unknown")
        raw_requirement = criterion.get("requirement")
        requirement = raw_requirement if isinstance(raw_requirement, dict) else {}
        requirement_id = _uuid(requirement.get("entity_id"))
        entity = entities_by_id.get(requirement_id) if requirement_id is not None else None
        if entity is None or entity.archived_at is not None:
            reasons.append(
                {
                    "criterion_id": criterion_id,
                    "reason": "requirement_unavailable",
                    "entity_id": str(requirement_id) if requirement_id is not None else "invalid",
                }
            )
        else:
            current_revision = requirement_revision_sha256(session, entity)
            if current_revision != requirement.get("revision_sha256"):
                reasons.append(
                    {
                        "criterion_id": criterion_id,
                        "reason": "requirement_revised",
                        "entity_id": str(requirement_id),
                        "current_revision_sha256": current_revision,
                    }
                )
        for hazard in criterion.get("hazards", []):
            if not isinstance(hazard, dict):
                continue
            hazard_id = _uuid(hazard.get("entity_id"))
            hazard_entity = entities_by_id.get(hazard_id) if hazard_id is not None else None
            if hazard_entity is None or hazard_entity.archived_at is not None:
                reasons.append(
                    {
                        "criterion_id": criterion_id,
                        "reason": "hazard_unavailable",
                        "entity_id": str(hazard_id) if hazard_id is not None else "invalid",
                    }
                )
            else:
                current_revision = requirement_revision_sha256(session, hazard_entity)
                if current_revision != hazard.get("revision_sha256"):
                    reasons.append(
                        {
                            "criterion_id": criterion_id,
                            "reason": "hazard_revised",
                            "entity_id": str(hazard_id),
                            "current_revision_sha256": current_revision,
                        }
                    )
        raw_evidence = criterion.get("evidence")
        evidence = raw_evidence if isinstance(raw_evidence, dict) else {}
        evidence_id = _uuid(evidence.get("file_id"))
        file = files.get(evidence_id) if evidence_id is not None else None
        if (
            file is None
            or file.project_id != run.project_id
            or file.tenant_id != run.tenant_id
            or file.project_branch_id != run.project_branch_id
            or file.archived_at is not None
            or file.deleted_at is not None
        ):
            reasons.append(
                {
                    "criterion_id": criterion_id,
                    "reason": "evidence_unavailable",
                    "file_id": str(evidence_id) if evidence_id is not None else "invalid",
                }
            )
        elif file.content_hash != evidence.get("sha256"):
            reasons.append(
                {
                    "criterion_id": criterion_id,
                    "reason": "evidence_changed",
                    "file_id": str(evidence_id),
                    "current_sha256": file.content_hash or "missing",
                }
            )
        maximum_age = criterion.get("maximum_snapshot_age_seconds")
        if isinstance(maximum_age, (int, float)) and captured_at is not None:
            if (now - captured_at).total_seconds() > float(maximum_age):
                reasons.append({"criterion_id": criterion_id, "reason": "world_snapshot_expired"})
    status = "refresh_required" if reasons else "current"
    return {
        "schema": VERIFICATION_REFRESH_SCHEMA,
        "status": status,
        "checked_at": now.isoformat(),
        "reasons": reasons,
        "refresh_fingerprint": verification_refresh_fingerprint(
            assessment=assessment,
            status=status,
            reasons=reasons,
        ),
    }


def verification_refresh_fingerprint(
    *,
    assessment: dict[str, Any],
    status: str,
    reasons: list[dict[str, str]],
) -> str:
    """Hash the immutable assessment and exact current invalidation basis."""

    canonical_reasons = sorted(
        reasons,
        key=lambda value: json.dumps(value, sort_keys=True, separators=(",", ":")),
    )
    encoded = json.dumps(
        {
            "assessment": assessment,
            "status": status,
            "reasons": canonical_reasons,
        },
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _assessment(run: OntologyOperationRun) -> dict[str, Any] | None:
    result = run.result if isinstance(run.result, dict) else {}
    resource_task = result.get("resource_task")
    external = resource_task.get("external_task") if isinstance(resource_task, dict) else None
    assessment = external.get("verification_assessment") if isinstance(external, dict) else None
    if not isinstance(assessment, dict):
        return None
    if assessment.get("schema") != VERIFICATION_ASSESSMENT_SCHEMA:
        return None
    return assessment


def _uuid(value: object) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError, AttributeError):
        return None


def _datetime(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.astimezone(timezone.utc) if parsed.tzinfo is not None else None


__all__ = [
    "VERIFICATION_REFRESH_SCHEMA",
    "verification_refresh_statuses",
    "verification_refresh_fingerprint",
    "verification_subject_entity_ids",
]
