"""Relationship targets that belong to another project of the same tenant.

A relationship mapping may name ``target_project_id``: the target mapping, its
table and its entity type then belong to that project. The relationship still
belongs to the mapping's own project, and a run never writes the other
project's rows (rule 5 of the shared ontology). Targets are looked up on the
owner's Main (rule 3), through the owner's identity resolution (rule 6), and a
target that cannot be found is recorded as unresolved: the
``unresolved_target_policy`` that creates a placeholder entity never applies,
because a placeholder would be a new entity in the other project.

A mapping saved with ``target_project_id`` equal to its own project is stored
without the key, so a present key always means another project.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from typing import Any

from sqlmodel import Session

from backend.core.ontology.cross_project import projects_share_tenant
from backend.models.projects.projects import Project
from backend.modules.ontology.tabular_mapping.common import MappingValidationError
from backend.modules.ontology.tabular_mapping.identifier_relationships import (
    SOURCE_RECORD_PROJECT_KEY,
    source_record_project,
    source_record_type,
)

TARGET_PROJECT_KEY = "target_project_id"


def foreign_target_project(
    relationship: Mapping[str, Any], source_project_id: uuid.UUID
) -> uuid.UUID | None:
    """The other project a relationship's targets belong to, or ``None`` for its own."""

    raw = relationship.get(TARGET_PROJECT_KEY)
    if raw in (None, ""):
        return None
    try:
        project_id = uuid.UUID(str(raw))
    except ValueError as exc:
        raise MappingValidationError(f"{TARGET_PROJECT_KEY} {raw!r} is not a valid UUID.") from exc
    return None if project_id == source_project_id else project_id


def ensure_target_project_in_tenant(
    session: Session,
    *,
    source_project_id: uuid.UUID,
    target_project_id: uuid.UUID,
    label: str,
) -> None:
    """Refuse a target project that does not belong to the source project's tenant."""

    if not projects_share_tenant(session, source_project_id, target_project_id):
        raise MappingValidationError(
            f"{label}: project {target_project_id} does not exist in this project's organization."
        )


def require_readable_foreign_targets(
    session: Session,
    *,
    user_or_id: Any,
    project_id: uuid.UUID,
    mapping_config: Mapping[str, Any],
) -> None:
    """Refuse a mapping that targets a project its writer cannot read.

    Run when a person or agent saves a mapping. Each materialization run checks
    the project and its records again for the people it acts for
    (``materialization.foreign_target_access``), since access can change after
    the mapping is saved.
    """

    relationships = mapping_config.get("relationship_mappings")
    if not isinstance(relationships, list):
        return
    for index, relationship in enumerate(relationships):
        if not isinstance(relationship, Mapping):
            continue
        _require_readable_record_project(
            session, user_or_id=user_or_id, project_id=project_id, index=index, rel=relationship
        )
        target_project_id = foreign_target_project(relationship, project_id)
        if target_project_id is None:
            continue
        _require_project_read(
            session,
            user_or_id=user_or_id,
            project_id=target_project_id,
            refusal=(
                f"relationship_mappings[{index}].target_project_id: you cannot read project "
                f"{target_project_id}, so a relationship cannot target it."
            ),
        )
        _require_readable_target_columns(
            session,
            project_id=project_id,
            index=index,
            relationship=relationship,
            target_project_id=target_project_id,
        )


def _require_readable_record_project(
    session: Session,
    *,
    user_or_id: Any,
    project_id: uuid.UUID,
    index: int,
    rel: Mapping[str, Any],
) -> None:
    """Refuse an entry reading record ids of a project its writer cannot read.

    The run reads those records' identifier claims on the writer's behalf, so
    which rows link would tell the writer what the records claim.
    """

    if source_record_type(rel) is None:
        return
    try:
        record_project_id = source_record_project(rel, project_id)
    except ValueError as exc:
        raise MappingValidationError(f"relationship_mappings[{index}]: {exc}") from exc
    if record_project_id == project_id:
        return
    _require_project_read(
        session,
        user_or_id=user_or_id,
        project_id=record_project_id,
        refusal=(
            f"relationship_mappings[{index}].{SOURCE_RECORD_PROJECT_KEY}: you cannot read "
            f"project {record_project_id}, so a relationship cannot read its records."
        ),
    )


def _require_project_read(
    session: Session, *, user_or_id: Any, project_id: uuid.UUID, refusal: str
) -> None:
    """Refuse with ``refusal`` unless the writer may read ``project_id``'s ontology data."""

    from fastapi import HTTPException

    from backend.core.auth.asset_capability import verify_project_capability

    try:
        verify_project_capability(session, project_id, user_or_id, "ontology.data.read")
    except HTTPException as exc:
        raise MappingValidationError(refusal) from exc


def _target_identity_columns(relationship: Mapping[str, Any], target_mapping: Any) -> list[str]:
    configured = (
        (target_mapping.mapping_config or {}).get("identity_columns") if target_mapping else None
    )
    columns: list[str] = []
    for source in (relationship.get("target_identity_columns"), configured):
        if isinstance(source, list):
            columns.extend(str(column) for column in source if column not in (None, ""))
    return list(dict.fromkeys(columns))


def _require_readable_target_columns(
    session: Session,
    *,
    project_id: uuid.UUID,
    index: int,
    relationship: Mapping[str, Any],
    target_project_id: uuid.UUID,
) -> None:
    """Refuse targets matched on columns of the owner's table that the writer cannot read.

    The run reads the target table's identity columns on the writer's behalf. A
    column hidden from the writer would let the mapping learn, through which links
    resolve, values the writer is not cleared to see.
    """

    from backend.core.ontology.owner_scope import owner_main_scope
    from backend.core.tables.access.governor import ReadGovernor
    from backend.models.tables.data_tables import DataTable
    from backend.modules.ontology.tabular_mapping.materialization.target_mapping_lookup import (
        lookup_target_mapping,
    )

    source = session.get(Project, project_id)
    target_mapping = lookup_target_mapping(
        session,
        project_id=project_id,
        tenant_id=source.tenant_id if source is not None else None,
        rel=dict(relationship),
    )
    raw_table_id = (
        target_mapping.datatable_id
        if target_mapping is not None
        else relationship.get("target_datatable_id")
    )
    if raw_table_id in (None, ""):
        return
    with owner_main_scope(target_project_id, session):
        table = session.get(DataTable, uuid.UUID(str(raw_table_id)))
    if table is None or table.project_id != target_project_id:
        raise MappingValidationError(
            f"relationship_mappings[{index}]: you cannot read the target table in project "
            f"{target_project_id}, so a relationship cannot match its rows."
        )
    hidden = ReadGovernor.for_table(session, table).hidden_columns
    blocked = [
        column
        for column in _target_identity_columns(relationship, target_mapping)
        if column.casefold() in hidden
    ]
    if blocked:
        raise MappingValidationError(
            f"relationship_mappings[{index}]: you cannot read target column(s) "
            f"{', '.join(blocked)} of the target table in project {target_project_id}, "
            "so a relationship cannot match on them."
        )


__all__ = [
    "TARGET_PROJECT_KEY",
    "ensure_target_project_in_tenant",
    "foreign_target_project",
    "require_readable_foreign_targets",
]
