"""Stop a mapped snapshot from reusing identities for different existing records."""

from __future__ import annotations

import hashlib
import math
from collections import defaultdict
from typing import Any

from sqlalchemy import cast, func, or_, text
from sqlalchemy.dialects.postgresql import JSONB, UUID, array
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import branch_scope_clause, current_project_branch_id
from backend.core.tables.access.governor import CompleteCopyRefused, ReadGovernor
from backend.core.tables.access.resolve import current_scope
from backend.core.tables.storage.tiered_read import read_rows
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.managed_pipelines.errors import ManagedPipelineValidationError


def validate_identity_guard_shape(value: Any) -> tuple[str, str, tuple[str, ...]]:
    if not isinstance(value, dict) or set(value) != {
        "group_column",
        "identity_column",
        "compare_columns",
    }:
        raise ManagedPipelineValidationError("Invalid record identity guard configuration")
    group, identity, compare = (
        value.get("group_column"),
        value.get("identity_column"),
        value.get("compare_columns"),
    )
    if (
        not isinstance(group, str)
        or not group.strip()
        or not isinstance(identity, str)
        or not identity.strip()
        or group == identity
        or not isinstance(compare, list)
        or not compare
        or any(not isinstance(x, str) or not x.strip() for x in compare)
        or len(set(compare)) != len(compare)
        or group in compare
        or identity in compare
    ):
        raise ManagedPipelineValidationError("Invalid record identity guard fields")
    return group, identity, tuple(compare)


def validate_identity_guard(
    value: Any, mapping: TabularOntologyMapping
) -> tuple[str, str, tuple[str, ...]]:
    group, identity, compare = validate_identity_guard_shape(value)
    config = mapping.mapping_config or {}
    if (
        config.get("identity_columns") != [identity]
        or config.get("aggregation", "row_per_entity") != "row_per_entity"
    ):
        raise ManagedPipelineValidationError(
            "Record identity guard requires a single mapped identity column"
        )
    direct = {
        (m.get("column"), m.get("property"))
        for m in config.get("property_mappings", [])
        if isinstance(m, dict)
    }
    if any((name, name) not in direct for name in (group, identity, *compare)):
        raise ManagedPipelineValidationError(
            "Record identity guard fields must map directly to properties"
        )
    string_fields = {
        item.get("column")
        for item in config.get("property_mappings", [])
        if isinstance(item, dict) and item.get("type") == "string"
    }
    if group not in string_fields or identity not in string_fields:
        raise ManagedPipelineValidationError("Record identity guard keys must be strings")
    return group, identity, compare


def _text(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    result = value.strip()
    return result or None


def _nonfinite(value: Any) -> bool:
    return isinstance(value, float) and not math.isfinite(value)


def _group_lock_key(project: Project, entity_type: str, group: str, value: str) -> int:
    data = f"{project.id}\0{entity_type}\0{group}\0{value}".encode()
    return int.from_bytes(hashlib.sha256(data).digest()[:8], "big", signed=True)


def guard_identity_snapshot(
    session: Session,
    *,
    project: Project,
    mapping: TabularOntologyMapping,
    rows: list[dict[str, Any]],
    config: Any,
) -> None:
    """Require unchanged identities and evidence when a group already exists.

    Group-scoped transaction locks serialize guarded writes, including first
    inserts. Existing rows are locked until the mapping transaction completes.
    """
    group, identity, compare = validate_identity_guard(config, mapping)
    if not rows:
        raise ManagedPipelineValidationError(
            "Record identity guard requires a complete, nonempty snapshot"
        )
    entity_type = str((mapping.mapping_config or {}).get("entity_type") or "").strip()
    if not entity_type:
        raise ManagedPipelineValidationError("Record identity guard requires an entity type")
    incoming: dict[str, dict[str, dict[str, Any]]] = defaultdict(dict)
    seen: set[str] = set()
    for row in rows:
        group_value, identity_value = _text(row.get(group)), _text(row.get(identity))
        if group_value is None or identity_value is None or identity_value in seen:
            raise ManagedPipelineValidationError(
                "Record identity guard requires unique, nonempty identities"
            )
        seen.add(identity_value)
        incoming[group_value][identity_value] = row
    locks = {_group_lock_key(project, entity_type, group, value) for value in incoming}
    locks.update(_group_lock_key(project, entity_type, identity, value) for value in seen)
    session.execute(
        text(
            "SELECT pg_advisory_xact_lock(lock_key) FROM "
            "(SELECT unnest(CAST(:keys AS bigint[])) AS lock_key ORDER BY 1) locks"
        ),
        {"keys": sorted(locks)},
    )
    readable = cast(func.lodge_readable_properties("entity", Entity.id, Entity.properties), JSONB)
    group_value_sql = func.btrim(readable[group].astext)
    identity_value_sql = func.btrim(readable[identity].astext)
    scope_filter = (
        col(Entity.project_id) == project.id,
        col(Entity.entity_type) == entity_type,
        col(Entity.archived_at).is_(None),
        branch_scope_clause(Entity),
    )
    if not current_scope(session, project.id).unrestricted:
        visible_ids = (
            select(func.coalesce(func.array_agg(Entity.id), array([], type_=UUID)))
            .where(*scope_filter)
            .scalar_subquery()
        )
        if not session.scalar(
            select(
                func.lodge_identity_population_complete(
                    project.id, entity_type, visible_ids, current_project_branch_id()
                )
            )
        ):
            raise ManagedPipelineValidationError(
                "Record identity guard requires access to every existing record of this type"
            )
    ambiguous = session.exec(
        select(Entity.id)
        .where(*scope_filter)
        .where(
            or_(
                group_value_sql.is_(None),
                group_value_sql == "",
                func.jsonb_typeof(readable[group]) != "string",
                identity_value_sql.is_(None),
                identity_value_sql == "",
                func.jsonb_typeof(readable[identity]) != "string",
            )
        )
        .limit(1)
    ).first()
    if ambiguous is not None:
        raise ManagedPipelineValidationError(
            "Existing records have ambiguous identities; review before mapping"
        )
    existing = session.exec(
        select(Entity, readable)
        .where(*scope_filter)
        .where(or_(group_value_sql.in_(list(incoming)), identity_value_sql.in_(list(seen))))
        .with_for_update(of=Entity)
    ).all()
    grouped: dict[str, dict[str, dict[str, Any]]] = defaultdict(dict)
    for _entity, props in existing:
        props = props or {}
        group_value, identity_value = _text(props.get(group)), _text(props.get(identity))
        if (
            group_value not in incoming
            or identity_value is None
            or identity_value in grouped[group_value]
        ):
            raise ManagedPipelineValidationError(
                "Existing records have ambiguous identities; review before mapping"
            )
        grouped[group_value][identity_value] = props
    for group_value, before in grouped.items():
        after = incoming[group_value]
        if before.keys() != after.keys():
            raise ManagedPipelineValidationError(
                "Existing record identities changed; review before mapping"
            )
        for key, old in before.items():
            new = after[key]
            if any(
                field not in old
                or field not in new
                or _nonfinite(old[field])
                or _nonfinite(new[field])
                or old[field] != new[field]
                or isinstance(old[field], bool) != isinstance(new[field], bool)
                for field in compare
            ):
                raise ManagedPipelineValidationError(
                    "Existing record identity evidence changed; review before mapping"
                )


def guard_identity_table(
    session: Session,
    *,
    project: Project,
    mapping: TabularOntologyMapping,
    table: DataTable,
    config: Any,
    transaction_id: Any = None,
) -> None:
    """Read every row at the pinned transaction; a partial read cannot pass."""
    message = "Record identity guard requires complete table access"
    try:
        governor = ReadGovernor.for_complete_copy(session, table, inspect_rows=True)
    except PermissionError as exc:
        raise ManagedPipelineValidationError(message) from exc
    try:
        rows = read_rows(
            session,
            table,
            transaction_id=transaction_id,
            governor=governor,
        ).rows
    except CompleteCopyRefused as exc:
        raise ManagedPipelineValidationError(message) from exc
    guard_identity_snapshot(
        session, project=project, mapping=mapping, rows=list(rows), config=config
    )
