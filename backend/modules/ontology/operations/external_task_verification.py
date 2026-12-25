"""Requirement-bound verification assessments for governed external tasks."""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlmodel import Session

from backend.core.ontology.branch_visibility import is_owned_by
from backend.models.file_asset import FileAsset
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.models.knowledge.site_models import SiteModelVersion, SpatialWorldSnapshot
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.operations.protected_values import effect_properties

VERIFICATION_ASSESSMENT_SCHEMA = "lodge.engineering-verification-assessment.v1"
MAX_VERIFICATION_CRITERIA = 32
MAX_HAZARDS_PER_CRITERION = 32
_CRITERION_ID = re.compile(r"^[A-Za-z][A-Za-z0-9_.:-]{0,127}$")
_METHODS = {"analysis", "demonstration", "inspection", "test"}


def parse_verification_criteria(config: dict[str, Any]) -> list[dict[str, Any]]:
    """Validate requirement bindings without silently inventing defaults."""

    raw = config.get("verification_criteria", [])
    if not isinstance(raw, list):
        raise OperationValidationError("external_task verification_criteria must be a list")
    if len(raw) > MAX_VERIFICATION_CRITERIA:
        raise OperationValidationError(
            f"external_task supports at most {MAX_VERIFICATION_CRITERIA} verification criteria"
        )
    parsed: list[dict[str, Any]] = []
    criterion_ids: set[str] = set()
    configured_metrics = {
        str(row.get("name")): row
        for row in config.get("result_metric_requirements", [])
        if isinstance(row, dict) and isinstance(row.get("name"), str)
    }
    for index, value in enumerate(raw):
        prefix = f"external_task verification_criteria[{index}]"
        allowed = {
            "criterion_id",
            "requirement_entity_id",
            "metric_name",
            "method",
            "evidence_output_name",
            "maximum_snapshot_age_seconds",
            "hazard_entity_ids",
        }
        if not isinstance(value, dict) or set(value) - allowed:
            raise OperationValidationError(f"{prefix} has an invalid shape")
        criterion_id = value.get("criterion_id")
        if (
            not isinstance(criterion_id, str)
            or not _CRITERION_ID.fullmatch(criterion_id)
            or criterion_id in criterion_ids
        ):
            raise OperationValidationError(f"{prefix}.criterion_id must be valid and unique")
        try:
            requirement_entity_id = uuid.UUID(str(value.get("requirement_entity_id")))
        except (TypeError, ValueError) as exc:
            raise OperationValidationError(
                f"{prefix}.requirement_entity_id must be a UUID"
            ) from exc
        metric_name = value.get("metric_name")
        if not isinstance(metric_name, str) or metric_name not in configured_metrics:
            raise OperationValidationError(
                f"{prefix}.metric_name must name a configured result metric"
            )
        method = value.get("method")
        if method not in _METHODS:
            raise OperationValidationError(f"{prefix}.method must be one of {sorted(_METHODS)!r}")
        evidence_output_name = value.get("evidence_output_name")
        if not isinstance(evidence_output_name, str) or not re.fullmatch(
            r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", evidence_output_name
        ):
            raise OperationValidationError(f"{prefix}.evidence_output_name is invalid")
        maximum_age = value.get("maximum_snapshot_age_seconds")
        if maximum_age is not None and (
            isinstance(maximum_age, bool)
            or not isinstance(maximum_age, (int, float))
            or not 1 <= float(maximum_age) <= 31_536_000
        ):
            raise OperationValidationError(
                f"{prefix}.maximum_snapshot_age_seconds must be between 1 and 31536000"
            )
        hazard_entity_ids = _entity_ids(
            value.get("hazard_entity_ids", []),
            prefix=f"{prefix}.hazard_entity_ids",
            maximum=MAX_HAZARDS_PER_CRITERION,
        )
        criterion = {
            "criterion_id": criterion_id,
            "requirement_entity_id": str(requirement_entity_id),
            "metric_name": metric_name,
            "method": method,
            "evidence_output_name": evidence_output_name,
            "hazard_entity_ids": [str(value) for value in hazard_entity_ids],
        }
        if maximum_age is not None:
            criterion["maximum_snapshot_age_seconds"] = float(maximum_age)
        parsed.append(criterion)
        criterion_ids.add(criterion_id)
    return parsed


def bind_verification_criteria(
    session: Session,
    *,
    run: OntologyOperationRun,
    config: dict[str, Any],
) -> list[dict[str, Any]]:
    """Freeze the exact requirement revisions used by this execution."""

    bound: list[dict[str, Any]] = []
    for criterion in parse_verification_criteria(config):
        entity = _scoped_entity(
            session,
            run=run,
            entity_id=uuid.UUID(criterion["requirement_entity_id"]),
            label=f"verification criterion {criterion['criterion_id']!r} requirement",
        )
        hazards = [
            _scoped_entity(
                session,
                run=run,
                entity_id=uuid.UUID(value),
                label=f"verification criterion {criterion['criterion_id']!r} hazard",
            )
            for value in criterion["hazard_entity_ids"]
        ]
        bound.append(
            {
                **criterion,
                "requirement": {
                    "entity_id": str(entity.id),
                    "name": entity.canonical_name,
                    "entity_type": entity.entity_type,
                    "revision_sha256": requirement_revision_sha256(session, entity),
                    "updated_at": entity.updated_at.isoformat(),
                },
                "hazards": [_entity_revision(session, value) for value in hazards],
            }
        )
    return bound


def build_verification_assessment(
    *,
    criteria: list[dict[str, Any]],
    metric_evaluation: dict[str, Any] | None,
    evidence_files: dict[str, FileAsset],
    run: OntologyOperationRun,
    model: SiteModelVersion,
    snapshot: SpatialWorldSnapshot,
    evaluated_at: datetime | None = None,
) -> dict[str, Any] | None:
    """Build a fail-closed assessment; never turn evidence into automatic closure."""

    if not criteria:
        return None
    now = evaluated_at or datetime.now(timezone.utc)
    metrics = {row["name"]: row for row in (metric_evaluation or {}).get("metrics", [])}
    captured_at = _snapshot_captured_at(snapshot)
    assessments: list[dict[str, Any]] = []
    for criterion in criteria:
        reasons: list[str] = []
        metric = metrics.get(criterion["metric_name"])
        evidence = evidence_files.get(criterion["evidence_output_name"])
        if metric is None:
            reasons.append("metric_evaluation_missing")
        if evidence is None:
            reasons.append("governed_evidence_missing")
        maximum_age = criterion.get("maximum_snapshot_age_seconds")
        snapshot_age_seconds = max(0.0, (now - captured_at).total_seconds())
        if maximum_age is not None and snapshot_age_seconds > maximum_age:
            reasons.append("world_snapshot_stale")
        if reasons:
            status = "indeterminate"
        else:
            assert metric is not None
            status = "passed" if metric["passed"] else "failed"
        row: dict[str, Any] = {
            "criterion_id": criterion["criterion_id"],
            "requirement": criterion["requirement"],
            "hazards": criterion.get("hazards", []),
            "method": criterion["method"],
            "status": status,
            "reasons": reasons,
            "metric": metric,
            "evidence": (
                {
                    "output_name": criterion["evidence_output_name"],
                    "file_id": str(evidence.id),
                    "filename": evidence.filename,
                    "content_type": evidence.content_type,
                    "size_bytes": evidence.size_bytes,
                    "sha256": evidence.content_hash,
                }
                if evidence is not None
                else None
            ),
            "snapshot_age_seconds": snapshot_age_seconds,
        }
        if maximum_age is not None:
            row["maximum_snapshot_age_seconds"] = maximum_age
        assessments.append(row)
    overall = (
        "indeterminate"
        if any(row["status"] == "indeterminate" for row in assessments)
        else "failed"
        if any(row["status"] == "failed" for row in assessments)
        else "passed"
    )
    return {
        "schema": VERIFICATION_ASSESSMENT_SCHEMA,
        "status": overall,
        "evaluated_at": now.isoformat(),
        "operation_run_id": str(run.id),
        "basis": {
            "site_model_id": str(model.id),
            "world_snapshot_id": str(snapshot.id),
            "world_snapshot_sha256": snapshot.content_hash,
            "world_snapshot_captured_at": captured_at.isoformat(),
        },
        "criteria": assessments,
        "decision_effect": "evidence_only",
        "closure": {
            "status": "requires_human_disposition",
            "automatic": False,
        },
    }


def failed_verification_criterion_ids(assessment: dict[str, Any] | None) -> list[str]:
    if assessment is None:
        return []
    return [str(row["criterion_id"]) for row in assessment["criteria"] if row["status"] != "passed"]


def requirement_revision_sha256(session: Session, entity: Entity) -> str:
    from backend.modules.ontology.record_rendering import render_entity
    from backend.workers.access_context import system_access_active

    properties = (
        (render_entity(session, entity) or {}).get("properties", {})
        if system_access_active()
        else effect_properties(session, entity)
    )
    payload = {
        "id": str(entity.id),
        "entity_type": entity.entity_type,
        "canonical_name": entity.canonical_name,
        "properties": properties,
        "review_status": entity.review_status,
        "updated_at": entity.updated_at.isoformat(),
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _entity_revision(session: Session, entity: Entity) -> dict[str, Any]:
    return {
        "entity_id": str(entity.id),
        "name": entity.canonical_name,
        "entity_type": entity.entity_type,
        "revision_sha256": requirement_revision_sha256(session, entity),
        "updated_at": entity.updated_at.isoformat(),
    }


def _scoped_entity(
    session: Session,
    *,
    run: OntologyOperationRun,
    entity_id: uuid.UUID,
    label: str,
) -> Entity:
    entity = session.get(Entity, entity_id)
    if (
        entity is None
        or entity.archived_at is not None
        or entity.project_id != run.project_id
        or entity.tenant_id != run.tenant_id
        or not is_owned_by(entity, run.project_branch_id, session)
    ):
        raise OperationValidationError(f"{label} is unavailable")
    return entity


def _entity_ids(value: object, *, prefix: str, maximum: int) -> list[uuid.UUID]:
    if not isinstance(value, list) or len(value) > maximum:
        raise OperationValidationError(f"{prefix} must contain at most {maximum} UUIDs")
    parsed: list[uuid.UUID] = []
    for item in value:
        try:
            entity_id = uuid.UUID(str(item))
        except (TypeError, ValueError) as exc:
            raise OperationValidationError(f"{prefix} must contain UUIDs") from exc
        if entity_id in parsed:
            raise OperationValidationError(f"{prefix} must not contain duplicates")
        parsed.append(entity_id)
    return parsed


def _snapshot_captured_at(snapshot: SpatialWorldSnapshot) -> datetime:
    raw = snapshot.snapshot.get("captured_at")
    if not isinstance(raw, str):
        raise OperationValidationError("verification world snapshot has no capture time")
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError as exc:
        raise OperationValidationError(
            "verification world snapshot capture time is invalid"
        ) from exc
    if parsed.tzinfo is None:
        raise OperationValidationError(
            "verification world snapshot capture time requires a timezone"
        )
    return parsed.astimezone(timezone.utc)


__all__ = [
    "VERIFICATION_ASSESSMENT_SCHEMA",
    "bind_verification_criteria",
    "build_verification_assessment",
    "failed_verification_criterion_ids",
    "parse_verification_criteria",
    "requirement_revision_sha256",
]
