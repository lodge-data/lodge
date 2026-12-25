"""Import specialization relationship plans through graph-fact proposals."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlmodel import Session

from backend.models.knowledge.ontology_graph_fact_proposals import (
    GRAPH_FACT_KIND_RELATIONSHIP,
)
from backend.modules.assets import AssetKind
from backend.modules.ontology.graph_facts.service import (
    accept_graph_fact_proposal,
    upsert_graph_fact_proposal,
)
from backend.modules.ontology.identity_resolution.type_scope import world_entity_types
from backend.modules.ontology.specialization import (
    SPECIALIZATION_POLICY_VERSION,
    SPECIALIZATION_RELATIONSHIP_TYPE,
    ensure_specialization_relationship_type,
    require_specialization_endpoints,
)

RELATIONSHIP_PLAN_SCHEMA = "lodge.training.review_package_relationship_plan.v1"
PROJECTOR_ID = "m3_review_package_specialization"


@dataclass
class RelationshipPlanImportResult:
    applied: bool
    accepted: bool
    batch_id: str | None
    stats: dict[str, int]
    errors: list[dict[str, Any]] = field(default_factory=list)

    @property
    def verdict(self) -> str:
        if self.errors:
            return "fail"
        if self.accepted:
            return "accepted"
        return "applied" if self.applied else "dry_run_pass"

    def to_json(self) -> dict[str, Any]:
        return {
            "schema": "lodge.identity_resolution.specialization_relationship_import.v1",
            "created_at": datetime.now(UTC).isoformat(),
            "batch_id": self.batch_id,
            "applied": self.applied,
            "accepted": self.accepted,
            "stats": self.stats,
            "errors": self.errors,
            "verdict": self.verdict,
        }


def import_specialization_relationship_plan_rows(
    session: Session,
    *,
    rows: list[dict[str, Any]],
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    actor_id: uuid.UUID | None = None,
    apply: bool = False,
    accept: bool = False,
    batch_id: str | None = None,
    max_errors: int = 20,
) -> RelationshipPlanImportResult:
    if accept and not apply:
        return RelationshipPlanImportResult(
            applied=False,
            accepted=False,
            batch_id=batch_id,
            stats=_empty_relationship_stats(len(rows)),
            errors=[{"line": None, "error": "accept requires apply"}],
        )

    stats = _empty_relationship_stats(len(rows))
    errors: list[dict[str, Any]] = []
    normalized_rows: list[dict[str, Any]] = []
    registered_world_types = world_entity_types(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
    )
    if apply and rows:
        ensure_specialization_relationship_type(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            created_by=actor_id,
        )
    for line_number, row in enumerate(rows, 1):
        try:
            normalized = validate_relationship_plan_row(row)
            require_specialization_endpoints(
                session,
                tenant_id=tenant_id,
                project_id=project_id,
                from_entity_id=normalized["from_entity_id"],
                to_entity_id=normalized["to_entity_id"],
                registered_world_types=registered_world_types,
            )
            normalized_rows.append(normalized)
            stats["valid"] += 1
        except Exception as exc:
            if len(errors) < max_errors:
                errors.append({"line": line_number, "error": str(exc)})

    if errors or not apply:
        return RelationshipPlanImportResult(
            applied=False,
            accepted=False,
            batch_id=batch_id,
            stats=stats,
            errors=errors,
        )

    for row in normalized_rows:
        result = upsert_graph_fact_proposal(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            fact_kind=GRAPH_FACT_KIND_RELATIONSHIP,
            title=_relationship_title(row),
            proposed_payload={"properties": row["properties"]},
            rationale=row["rationale"],
            protected=True,
            source_asset_kind=AssetKind.ENTITY,
            source_asset_id=row["from_entity_id"],
            evidence_summary=row["evidence_summary"],
            projector_id=PROJECTOR_ID,
            write_scope=f"{PROJECTOR_ID}:{batch_id or 'batch'}",
            confidence=row["confidence"],
            from_entity_id=row["from_entity_id"],
            to_entity_id=row["to_entity_id"],
            relationship_type=SPECIALIZATION_RELATIONSHIP_TYPE,
            proposed_by=actor_id,
            review_policy={
                "schema": "lodge.identity_resolution.multi_outcome_specialization.v1",
                "package_id": row["package_id"],
                "batch_id": batch_id,
                "auto_accept_allowed": bool(accept),
            },
        )
        if result.suppressed:
            stats["suppressed"] += 1
            continue
        if result.created:
            stats["created"] += 1
        else:
            stats["updated"] += 1
        if accept:
            accept_graph_fact_proposal(
                session,
                result.proposal.id,
                tenant_id=tenant_id,
                project_id=project_id,
                actor_id=actor_id,
                note=f"Multi-outcome specialization import {batch_id or 'batch'}",
            )
            stats["accepted"] += 1

    return RelationshipPlanImportResult(
        applied=True,
        accepted=accept,
        batch_id=batch_id,
        stats=stats,
    )


def validate_relationship_plan_row(row: dict[str, Any]) -> dict[str, Any]:
    if row.get("schema") != RELATIONSHIP_PLAN_SCHEMA:
        raise ValueError(f"schema must be {RELATIONSHIP_PLAN_SCHEMA}")
    relationship_type = _required_string(row, "relationship_type")
    if relationship_type != SPECIALIZATION_RELATIONSHIP_TYPE:
        raise ValueError(f"relationship_type must be {SPECIALIZATION_RELATIONSHIP_TYPE}")
    confidence = row.get("confidence")
    if not isinstance(confidence, int | float) or not 0 <= float(confidence) <= 1:
        raise ValueError("confidence must be a number in [0, 1]")
    package_id = _required_string(row, "package_id")
    raw_properties = row.get("properties")
    properties: dict[str, Any] = dict(raw_properties) if isinstance(raw_properties, dict) else {}
    raw_m3 = properties.get("m3_adjudication")
    m3: dict[str, Any] = dict(raw_m3) if isinstance(raw_m3, dict) else {}
    properties = {
        **properties,
        "m3_adjudication": {
            **m3,
            "decision": "specialization_of",
            "identity_outcome": "protected_distinct",
            "policy_version": SPECIALIZATION_POLICY_VERSION,
            "source_package_id": package_id,
        },
    }
    return {
        "package_id": package_id,
        "from_entity_id": uuid.UUID(_required_string(row, "from_entity_id")),
        "to_entity_id": uuid.UUID(_required_string(row, "to_entity_id")),
        "relationship_type": relationship_type,
        "properties": properties,
        "confidence": float(confidence),
        "rationale": _required_string(row, "rationale"),
        "evidence_summary": str(row.get("evidence_summary") or row.get("rationale") or ""),
    }


def _empty_relationship_stats(rows: int) -> dict[str, int]:
    return {
        "rows": rows,
        "valid": 0,
        "created": 0,
        "updated": 0,
        "suppressed": 0,
        "accepted": 0,
    }


def _relationship_title(row: dict[str, Any]) -> str:
    return (
        f"Review specialization relationship from {row['from_entity_id']} to {row['to_entity_id']}"
    )


def _required_string(row: dict[str, Any], key: str) -> str:
    value = row.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{key} is required")
    return value.strip()


__all__ = [
    "PROJECTOR_ID",
    "RELATIONSHIP_PLAN_SCHEMA",
    "RelationshipPlanImportResult",
    "import_specialization_relationship_plan_rows",
    "validate_relationship_plan_row",
]
