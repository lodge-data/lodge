"""Validation for direct and join-table relationship mapping entries."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlmodel import Session

from backend.core.ontology.owner_scope import owner_main_scope
from backend.models.tables.data_tables import DataTable
from backend.modules.ontology.tabular_mapping.common import (
    MappingValidationError,
    _ensure_same_tabular_scope,
)
from backend.modules.ontology.tabular_mapping.foreign_targets import (
    TARGET_PROJECT_KEY,
    foreign_target_project,
)
from backend.modules.ontology.tabular_mapping.identifier_relationships import (
    ROW_REQUIRES_TARGET_KEY,
    SOURCE_RECORD_PROJECT_KEY,
    SOURCE_RECORD_TYPE_KEY,
    TARGET_IDENTIFIER_NAMESPACE_KEY,
    identifier_target_namespace,
)
from backend.modules.ontology.tabular_mapping.lineage import (
    referenced_mapping,
    relationship_target_version,
)
from backend.modules.ontology.tabular_mapping.source_value_format import (
    JSON_ARRAY_FORMAT,
    normalize_source_value_format,
)
from backend.modules.ontology.tabular_mapping.valid_time import (
    VALID_TIME_BOUND_KEYS,
    VALID_TIME_KEYS,
    parse_valid_time_constant,
    valid_time_key_set,
)
from backend.modules.ontology.tabular_mapping.validation.fields import _validate_columns
from backend.modules.ontology.tabular_mapping.validation.foreign_relationships import (
    validate_foreign_shape,
    validate_foreign_target_type,
)
from backend.modules.ontology.tabular_mapping.validation.identifier_relationships import (
    validate_identifier_relationship,
)
from backend.modules.ontology.tabular_mapping.validation.type_registry import (
    relationship_type_exists,
)

_RELATIONSHIP_MAPPING_KEYS = {
    "relationship_type",
    "source_columns",
    "target_identity_columns",
    "target_mapping_id",
    "target_datatable_id",
    "target_entity_type",
    "join_table_id",
    "join_source_columns",
    "join_target_columns",
    "unresolved_target_policy",
    "confidence",
    "valid_from_column",
    "valid_to_column",
    "valid_from_date",
    "valid_to_date",
    "valid_time_mode",
    "source_value_format",
    TARGET_PROJECT_KEY,
    TARGET_IDENTIFIER_NAMESPACE_KEY,
    SOURCE_RECORD_TYPE_KEY,
    SOURCE_RECORD_PROJECT_KEY,
    ROW_REQUIRES_TARGET_KEY,
}
_JOIN_KEYS = ("join_table_id", "join_source_columns", "join_target_columns")


def validate_relationship_mappings(
    session: Session,
    *,
    datatable: DataTable,
    tenant_id: uuid.UUID | None,
    mapping_config: dict[str, Any],
) -> list[dict[str, Any]]:
    relationships = mapping_config.get("relationship_mappings") or []
    if not isinstance(relationships, list):
        raise MappingValidationError("relationship_mappings must be a list.")
    validated: list[dict[str, Any]] = []
    for idx, rel in enumerate(relationships):
        validated.append(
            _validate_relationship_mapping(
                session,
                datatable=datatable,
                tenant_id=tenant_id,
                mapping_config=mapping_config,
                rel=rel,
                idx=idx,
            )
        )
    return validated


def _validate_relationship_mapping(
    session: Session,
    *,
    datatable: DataTable,
    tenant_id: uuid.UUID | None,
    rel: Any,
    idx: int,
    mapping_config: dict[str, Any],
) -> dict[str, Any]:
    if not isinstance(rel, dict):
        raise MappingValidationError(f"relationship_mappings[{idx}] must be an object.")
    unknown_keys = sorted(set(rel) - _RELATIONSHIP_MAPPING_KEYS)
    if unknown_keys:
        raise MappingValidationError(
            f"relationship_mappings[{idx}] has unsupported key(s): {unknown_keys}. "
            f"Supported keys: {sorted(_RELATIONSHIP_MAPPING_KEYS)}."
        )
    rel_type = str(rel.get("relationship_type") or "").strip()
    if rel.get("valid_time_mode") not in (None, "auto", "undated"):
        raise MappingValidationError("valid_time_mode must be auto or undated.")
    if rel.get("valid_time_mode") == "undated" and any(
        valid_time_key_set(rel.get(k)) for k in VALID_TIME_KEYS
    ):
        raise MappingValidationError(
            "Undated relationships cannot bind validity columns or validity dates."
        )
    if not relationship_type_exists(
        session,
        project_id=datatable.project_id,
        tenant_id=tenant_id,
        name=rel_type,
    ):
        raise MappingValidationError(
            f"relationship_mappings[{idx}].relationship_type {rel_type!r} "
            "does not exist in this project ontology registry."
        )
    foreign = foreign_target_project(rel, datatable.project_id)
    if foreign is not None:
        validate_foreign_shape(
            session, datatable=datatable, idx=idx, rel_type=rel_type, foreign=foreign
        )
    if identifier_target_namespace(rel) is not None:
        by_identifier = validate_identifier_relationship(
            session,
            datatable=datatable,
            tenant_id=tenant_id,
            mapping_config=mapping_config,
            rel=rel,
            idx=idx,
            rel_type=rel_type,
            foreign=foreign,
        )
        _validate_valid_time(datatable, rel=by_identifier, idx=idx)
        return by_identifier
    if rel.get(ROW_REQUIRES_TARGET_KEY) not in (None, False):
        raise MappingValidationError(
            f"relationship_mappings[{idx}]: {ROW_REQUIRES_TARGET_KEY} applies only to a "
            f"target found by {TARGET_IDENTIFIER_NAMESPACE_KEY}."
        )
    if any(
        rel.get(key) not in (None, "")
        for key in (SOURCE_RECORD_TYPE_KEY, SOURCE_RECORD_PROJECT_KEY)
    ):
        raise MappingValidationError(
            f"relationship_mappings[{idx}]: {SOURCE_RECORD_TYPE_KEY} reads record ids, which "
            f"applies only to a target found by {TARGET_IDENTIFIER_NAMESPACE_KEY}."
        )
    source_cols = _string_columns(rel, idx=idx, key="source_columns")
    target_cols = _string_columns(rel, idx=idx, key="target_identity_columns")
    is_join = any(rel.get(key) not in (None, "", []) for key in _JOIN_KEYS)
    source_value_format = normalize_source_value_format(
        rel.get("source_value_format"),
        label=f"relationship_mappings[{idx}].source_value_format",
    )
    if source_value_format == JSON_ARRAY_FORMAT:
        _validate_fanned_source(rel, idx=idx, source_cols=source_cols, is_join=is_join)
    if is_join:
        _validate_relationship_join(
            session,
            datatable=datatable,
            tenant_id=tenant_id,
            rel=rel,
            idx=idx,
            source_cols=source_cols,
            target_cols=target_cols,
        )
    elif len(source_cols) != len(target_cols):
        raise MappingValidationError(
            f"relationship_mappings[{idx}] source/target identity column counts differ."
        )
    _validate_columns(datatable, source_cols, f"relationship_mappings[{idx}].source_columns")
    interval_table = _join_table(session, rel=rel, idx=idx) if is_join else datatable
    _validate_valid_time(interval_table, rel=rel, idx=idx)
    _validate_target(
        session,
        datatable=datatable,
        tenant_id=tenant_id,
        rel=rel,
        idx=idx,
        target_cols=target_cols,
    )
    validated = dict(rel, relationship_type=rel_type, source_value_format=source_value_format)
    if foreign is None:
        # Naming the mapping's own project is the same as naming none.
        validated.pop(TARGET_PROJECT_KEY, None)
    return validated


def _validate_fanned_source(
    rel: dict[str, Any],
    *,
    idx: int,
    source_cols: list[str],
    is_join: bool,
) -> None:
    """Constrain the shapes json_array can honestly describe.

    One column only. A composite key whose parts are arrays has no single
    correct reading -- pairing them elementwise and taking their cross product
    are both defensible and produce different graphs -- so the mapping has to
    say which, and today it cannot. Rejecting is the honest answer.

    Not the join-table form either. There the source column is matched against
    a join table rather than a target identity, and fanning it would silently
    change what the join matches on; the join table is itself the product's
    answer to one-to-many, so a mapping wanting both is describing something
    it should model as two mappings.
    """

    if len(source_cols) != 1:
        raise MappingValidationError(
            f"relationship_mappings[{idx}] source_value_format 'json_array' needs "
            f"exactly one source column; got {len(source_cols)}. A composite "
            "identity cannot fan out: pairing the arrays elementwise and taking "
            "their cross product are both plausible and mean different graphs."
        )
    if is_join:
        raise MappingValidationError(
            f"relationship_mappings[{idx}] source_value_format 'json_array' cannot "
            "be combined with the join-table form; the join table already "
            "expresses one-to-many."
        )


def _validate_relationship_join(
    session: Session,
    *,
    datatable: DataTable,
    tenant_id: uuid.UUID | None,
    rel: dict[str, Any],
    idx: int,
    source_cols: list[str],
    target_cols: list[str],
) -> None:
    present = [key for key in _JOIN_KEYS if rel.get(key) not in (None, "", [])]
    if len(present) != len(_JOIN_KEYS):
        missing = [key for key in _JOIN_KEYS if key not in present]
        raise MappingValidationError(
            f"relationship_mappings[{idx}] join-table form requires all of "
            f"{list(_JOIN_KEYS)}; missing {missing}."
        )
    join_source_cols = _nonempty_string_columns(rel, idx=idx, key="join_source_columns")
    join_target_cols = _nonempty_string_columns(rel, idx=idx, key="join_target_columns")
    if len(source_cols) != len(join_source_cols):
        raise MappingValidationError(
            f"relationship_mappings[{idx}]: source_columns ({len(source_cols)}) and "
            f"join_source_columns ({len(join_source_cols)}) counts differ."
        )
    if len(join_target_cols) != len(target_cols):
        raise MappingValidationError(
            f"relationship_mappings[{idx}]: join_target_columns ({len(join_target_cols)}) "
            f"and target_identity_columns ({len(target_cols)}) counts differ."
        )
    join_table = _join_table(session, rel=rel, idx=idx)
    _ensure_same_tabular_scope(
        source_project_id=datatable.project_id,
        source_tenant_id=tenant_id,
        target_project_id=join_table.project_id,
        target_tenant_id=join_table.tenant_id,
        label=f"relationship_mappings[{idx}].join_table_id",
    )
    _validate_columns(
        join_table,
        [*join_source_cols, *join_target_cols],
        f"relationship_mappings[{idx}] join table columns",
    )


def _validate_target(
    session: Session,
    *,
    datatable: DataTable,
    tenant_id: uuid.UUID | None,
    rel: dict[str, Any],
    idx: int,
    target_cols: list[str],
) -> None:
    foreign = foreign_target_project(rel, datatable.project_id)
    if foreign is None:
        _validate_target_in_project(
            session,
            datatable=datatable,
            tenant_id=tenant_id,
            rel=rel,
            idx=idx,
            target_cols=target_cols,
            target_project_id=datatable.project_id,
        )
        return
    # The target project's types, mappings and tables are read on its Main.
    with owner_main_scope(foreign, session):
        _validate_target_in_project(
            session,
            datatable=datatable,
            tenant_id=tenant_id,
            rel=rel,
            idx=idx,
            target_cols=target_cols,
            target_project_id=foreign,
        )


def _validate_target_in_project(
    session: Session,
    *,
    datatable: DataTable,
    tenant_id: uuid.UUID | None,
    rel: dict[str, Any],
    idx: int,
    target_cols: list[str],
    target_project_id: uuid.UUID,
) -> None:
    mapping_value = rel.get("target_mapping_id")
    table_value = rel.get("target_datatable_id")
    if not mapping_value and not table_value:
        raise MappingValidationError(
            f"relationship_mappings[{idx}] needs target_mapping_id or target_datatable_id."
        )
    target_mapping = None
    referenced_table_id = None
    if mapping_value:
        referenced = referenced_mapping(
            session,
            _uuid(mapping_value, f"relationship_mappings[{idx}].target_mapping_id"),
            project_id=target_project_id,
            tenant_id=tenant_id,
        )
        if referenced is not None:
            _ensure_same_tabular_scope(
                source_project_id=target_project_id,
                source_tenant_id=tenant_id,
                target_project_id=referenced.project_id,
                target_tenant_id=referenced.tenant_id,
                label=f"relationship_mappings[{idx}].target_mapping_id",
            )
            referenced_table_id = referenced.datatable_id
            # Any version of the target names its lineage; the version
            # holding the entities now is what this relationship targets.
            target_mapping = relationship_target_version(session, referenced)
        if target_mapping is None:
            raise MappingValidationError(
                f"relationship_mappings[{idx}].target_mapping_id was purged or no longer "
                "exists, and no active mapping took over its entities."
            )
        target_table = session.get(DataTable, target_mapping.datatable_id)
        if target_table is None:
            raise MappingValidationError(
                f"relationship_mappings[{idx}].target_mapping_id has no DataTable."
            )
    else:
        target_table = session.get(
            DataTable,
            _uuid(table_value, f"relationship_mappings[{idx}].target_datatable_id"),
        )
        if target_table is None:
            raise MappingValidationError(
                f"relationship_mappings[{idx}].target_datatable_id was not found."
            )
    _ensure_same_tabular_scope(
        source_project_id=target_project_id,
        source_tenant_id=tenant_id,
        target_project_id=target_table.project_id,
        target_tenant_id=target_table.tenant_id,
        label=f"relationship_mappings[{idx}] target DataTable",
    )
    if target_project_id != datatable.project_id:
        validate_foreign_target_type(
            session,
            rel=rel,
            idx=idx,
            tenant_id=tenant_id,
            target_project_id=target_project_id,
            target_mapping=target_mapping,
        )
    _validate_columns(
        target_table,
        target_cols,
        f"relationship_mappings[{idx}].target_identity_columns",
    )
    if target_mapping is not None:
        configured = target_mapping.mapping_config.get("identity_columns")
        if isinstance(configured, list) and all(isinstance(item, str) for item in configured):
            if list(configured) != target_cols:
                raise MappingValidationError(
                    f"relationship_mappings[{idx}].target_identity_columns must match "
                    "the target mapping identity_columns."
                )
        # The stored table may be the referenced version's, from before the
        # lineage moved to another table, or that table may since be gone; the
        # mapping reference decides the target either way.
        stored_table_id = (
            _uuid(table_value, f"relationship_mappings[{idx}].target_datatable_id")
            if table_value
            else None
        )
        if (
            stored_table_id is not None
            and stored_table_id not in {target_mapping.datatable_id, referenced_table_id}
            and session.get(DataTable, stored_table_id) is not None
        ):
            raise MappingValidationError(
                f"relationship_mappings[{idx}].target_datatable_id does not match "
                "target_mapping_id."
            )


def _validate_valid_time(table: DataTable, *, rel: dict[str, Any], idx: int) -> None:
    """Each bound reads one source column or one fixed date, and fixed dates are ordered."""
    fixed: dict[str, datetime] = {}
    for edge, (column_key, constant_key) in VALID_TIME_BOUND_KEYS.items():
        column, constant = rel.get(column_key), rel.get(constant_key)
        if valid_time_key_set(column) and valid_time_key_set(constant):
            raise MappingValidationError(
                f"relationship_mappings[{idx}] sets both {column_key} and {constant_key}. "
                "Bind each date to a source column or a fixed date, not both."
            )
        label = f"relationship_mappings[{idx}].{column_key}"
        if valid_time_key_set(column):
            if not isinstance(column, str):
                raise MappingValidationError(f"{label} must be a column name.")
            _validate_columns(table, [column], label)
        elif valid_time_key_set(constant):
            fixed[constant_key] = parse_valid_time_constant(
                constant, edge=edge, label=f"relationship_mappings[{idx}].{constant_key}"
            )
    if len(fixed) == 2 and fixed["valid_from_date"] > fixed["valid_to_date"]:
        raise MappingValidationError(
            f"relationship_mappings[{idx}].valid_from_date {rel['valid_from_date']!r} is after "
            f"valid_to_date {rel['valid_to_date']!r}."
        )


def _join_table(session: Session, *, rel: dict[str, Any], idx: int) -> DataTable:
    table = session.get(
        DataTable,
        _uuid(rel.get("join_table_id"), f"relationship_mappings[{idx}].join_table_id"),
    )
    if table is None or table.archived_at is not None:
        raise MappingValidationError(f"relationship_mappings[{idx}].join_table_id was not found.")
    return table


def _string_columns(rel: dict[str, Any], *, idx: int, key: str) -> list[str]:
    value = rel.get(key)
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise MappingValidationError(f"relationship_mappings[{idx}].{key} must be a list.")
    return list(value)


def _nonempty_string_columns(rel: dict[str, Any], *, idx: int, key: str) -> list[str]:
    value = _string_columns(rel, idx=idx, key=key)
    if not value:
        raise MappingValidationError(
            f"relationship_mappings[{idx}].{key} must be a non-empty list of strings."
        )
    return value


def _uuid(value: Any, label: str) -> uuid.UUID:
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError) as exc:
        raise MappingValidationError(f"{label} {value!r} is not a valid UUID.") from exc


__all__ = ["validate_relationship_mappings"]
