"""Shared helpers for read-only ontology path audits."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.modules.ontology.projection_registry.deterministic_relationships import (
    ATTRIBUTE_HUB_PROJECTOR_KEY,
    DOCUMENT_DECLARED_RELATIONSHIP_PROJECTOR_KEY,
    ROW_EDGE_PROJECTOR_KEY,
    SEMANTIC_FACT_LIFT_PROJECTOR_KEY,
    STRUCTURED_EVIDENCE_PROJECTOR_KEY,
    TABULAR_RELATIONSHIP_JOIN_PROJECTOR_KEY,
)

DETERMINISTIC_PROJECTOR_KEYS = (
    TABULAR_RELATIONSHIP_JOIN_PROJECTOR_KEY,
    SEMANTIC_FACT_LIFT_PROJECTOR_KEY,
    ATTRIBUTE_HUB_PROJECTOR_KEY,
    ROW_EDGE_PROJECTOR_KEY,
    STRUCTURED_EVIDENCE_PROJECTOR_KEY,
    DOCUMENT_DECLARED_RELATIONSHIP_PROJECTOR_KEY,
)


def rows(
    session: Session,
    sql: str,
    project: Project,
    extra: dict[str, Any] | None = None,
) -> list[Any]:
    return list(
        session.execute(
            text(sql),
            {**base_params(project), **(extra or {})},
        ).mappings()
    )


def one(
    session: Session,
    sql: str,
    project: Project,
    extra: dict[str, Any] | None = None,
) -> Any:
    return session.execute(
        text(sql),
        {**base_params(project), **(extra or {})},
    ).mappings().one()


def scalar(session: Session, sql: str, params: dict[str, Any]) -> Any:
    return session.execute(text(sql), params).scalar_one()


def row_dict(row: Any) -> dict[str, Any]:
    return {str(key): json_safe(value) for key, value in dict(row).items()}


def json_safe(value: Any) -> Any:
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    return value


def tenant_predicate_sql(alias: str) -> str:
    return f"((:tenant_id IS NULL AND {alias}.tenant_id IS NULL) OR {alias}.tenant_id = :tenant_id)"


def tenant_join_predicate_sql(left: str, right: str) -> str:
    return (
        f"(({right}.tenant_id IS NULL AND {left}.tenant_id IS NULL) "
        f"OR {left}.tenant_id = {right}.tenant_id)"
    )


def jsonb_locator_present_sql(expression: str) -> str:
    return (
        f"({expression} IS NOT NULL "
        f"AND {expression} != '{{}}'::jsonb "
        f"AND {expression} != 'null'::jsonb)"
    )


def base_params(project: Project) -> dict[str, Any]:
    return {"project_id": project.id, "tenant_id": project.tenant_id}


__all__ = [
    "DETERMINISTIC_PROJECTOR_KEYS",
    "base_params",
    "jsonb_locator_present_sql",
    "json_safe",
    "one",
    "row_dict",
    "rows",
    "scalar",
    "tenant_join_predicate_sql",
    "tenant_predicate_sql",
]
