"""Declared replacement of a mapping that lives on another DataTable.

A model upgrade writes its output to a new DataTable. A mapping on that table
names the mapping it takes over in ``mapping_config["replaces_mapping_id"]``.
Its rows then reach the replaced mapping's entities by the shared identity
columns, so the upgrade refreshes the same entity ids instead of creating a
parallel set: reviews, operation history, relationships and media links that
point at those ids stay attached.

Replacement is the cross-table form of the version supersede approval already
applies within one table. Both require the same entity type, identity columns
and row filter, so one source row identifies the same entity before and after.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy.sql.elements import ColumnElement
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import (
    branch_scope_clause,
    current_project_branch_id,
    visible_scoped_row_or_none,
)
from backend.models.project_branches import ProjectBranchChange
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.tabular_mapping.common import (
    MappingValidationError,
    _tenant_filter,
    normalized_row_filter,
)

REPLACES_MAPPING_ID_KEY = "replaces_mapping_id"
_ACTIVE = frozenset({"active"})
INACTIVE_MAPPING_STATUSES = frozenset({"superseded", "retired", "purged"})


def declared_replaced_mapping_id(config: dict[str, Any] | None) -> uuid.UUID | None:
    raw = (config or {}).get(REPLACES_MAPPING_ID_KEY)
    if raw in (None, ""):
        return None
    try:
        return uuid.UUID(str(raw))
    except ValueError as exc:
        raise MappingValidationError(f"Invalid {REPLACES_MAPPING_ID_KEY} {raw!r}.") from exc


def replacement_mismatch(
    replaced_config: dict[str, Any] | None, config: dict[str, Any] | None
) -> str | None:
    """Name the identity contract field that differs, or None when compatible."""
    replaced_config = replaced_config or {}
    config = config or {}
    if (
        str(replaced_config.get("entity_type") or "").strip()
        != str(config.get("entity_type") or "").strip()
    ):
        return "entity_type"
    # Same list as relationship target lookups compare, so a forwarded target
    # still matches the relationship's declared target_identity_columns.
    if replaced_config.get("identity_columns") != config.get("identity_columns"):
        return "identity_columns"
    if normalized_row_filter(replaced_config) != normalized_row_filter(config):
        return "row_filter"
    return None


def _visible_mappings(
    session: Session, *, tenant_id: uuid.UUID | None, criteria: list[ColumnElement[bool]]
) -> list[TabularOntologyMapping]:
    stmt = select(TabularOntologyMapping).where(
        *criteria, branch_scope_clause(TabularOntologyMapping)
    )
    return list(session.scalars(_tenant_filter(stmt, TabularOntologyMapping, tenant_id)).all())


def _visible_mapping(
    session: Session, mapping_id: uuid.UUID, *, tenant_id: uuid.UUID | None
) -> TabularOntologyMapping | None:
    mapping = visible_scoped_row_or_none(session, TabularOntologyMapping, mapping_id)
    return mapping if mapping is not None and mapping.tenant_id == tenant_id else None


def visible_mapping(
    session: Session, mapping_id: uuid.UUID, *, tenant_id: uuid.UUID | None
) -> TabularOntologyMapping | None:
    """The mapping with this id as the current branch and tenant see it."""
    return _visible_mapping(session, mapping_id, tenant_id=tenant_id)


def project_mappings_where(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    criteria: list[ColumnElement[bool]],
) -> list[TabularOntologyMapping]:
    """Mappings of the project in any status matching ``criteria``, branch- and tenant-scoped."""
    return _visible_mappings(
        session,
        tenant_id=tenant_id,
        criteria=[col(TabularOntologyMapping.project_id) == project_id, *criteria],
    )


def active_mappings_where(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    criteria: list[ColumnElement[bool]],
) -> list[TabularOntologyMapping]:
    """Active mappings of the project matching ``criteria``, branch- and tenant-scoped."""
    return project_mappings_where(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        criteria=[col(TabularOntologyMapping.status) == "active", *criteria],
    )


def declared_replacements(
    session: Session,
    replaced_id: uuid.UUID,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    statuses: frozenset[str],
) -> list[TabularOntologyMapping]:
    """Mappings in ``statuses`` that declare they replace ``replaced_id``.

    Keyed by id alone, so it still answers after the replaced row is gone
    (a merge purges a deleted table together with its mappings).
    """
    return _visible_mappings(
        session,
        tenant_id=tenant_id,
        criteria=[
            col(TabularOntologyMapping.project_id) == project_id,
            col(TabularOntologyMapping.status).in_(statuses),
            col(TabularOntologyMapping.mapping_config)[REPLACES_MAPPING_ID_KEY].astext
            == str(replaced_id),
        ],
    )


def _replacements_of(
    session: Session, replaced: TabularOntologyMapping, *, statuses: frozenset[str]
) -> list[TabularOntologyMapping]:
    """Mappings in ``statuses`` that declare they replace ``replaced``."""
    ids = {replaced.id}
    branch_id = current_project_branch_id()
    if branch_id is not None:
        logical_id = session.exec(
            select(ProjectBranchChange.logical_resource_id)
            .where(
                col(ProjectBranchChange.branch_id) == branch_id,
                col(ProjectBranchChange.resource_kind) == AssetKind.TABULAR_ONTOLOGY_MAPPING.value,
                col(ProjectBranchChange.resource_id) == replaced.id,
            )
            .execution_options(include_all_project_branches=True)
        ).first()
        if logical_id is not None:
            ids.add(logical_id)
    matches = [
        item
        for mapping_id in ids
        for item in declared_replacements(
            session,
            mapping_id,
            project_id=replaced.project_id,
            tenant_id=replaced.tenant_id,
            statuses=statuses,
        )
    ]
    return list({item.id: item for item in matches}.values())


def _active_versions_on_table(
    session: Session, mapping: TabularOntologyMapping
) -> list[TabularOntologyMapping]:
    return [
        version
        for version in _visible_mappings(
            session,
            tenant_id=mapping.tenant_id,
            criteria=[
                col(TabularOntologyMapping.project_id) == mapping.project_id,
                col(TabularOntologyMapping.datatable_id) == mapping.datatable_id,
                col(TabularOntologyMapping.status) == "active",
            ],
        )
        if replacement_mismatch(version.mapping_config, mapping.mapping_config) is None
    ]


def _column_types(datatable: DataTable) -> dict[str, Any]:
    return {
        column["name"]: column.get("type")
        for column in datatable.columns or []
        if isinstance(column, dict) and isinstance(column.get("name"), str)
    }


def _require_matching_identity_types(
    replaced_table: DataTable | None,
    datatable: DataTable,
    *,
    identity_columns: list[str],
    replaced_id: uuid.UUID,
    original_columns: list[dict[str, Any]] | None = None,
) -> None:
    """Row keys hash typed identity values: ``7`` and ``"7"`` are different rows."""
    if replaced_table is None:
        raise MappingValidationError(f"The table of mapping {replaced_id} no longer exists.")
    replaced_types = (
        {column["name"]: column.get("type") for column in original_columns}
        if original_columns is not None
        else _column_types(replaced_table)
    )
    types = _column_types(datatable)
    for column in identity_columns:
        if replaced_types.get(column) != types.get(column):
            raise MappingValidationError(
                f"Identity column {column!r} is {types.get(column)!r} here but "
                f"{replaced_types.get(column)!r} on the table of mapping {replaced_id}; "
                "the same identity must have the same type on both tables."
            )


def validate_mapping_replacement(
    session: Session,
    *,
    config: dict[str, Any],
    datatable: DataTable,
    tenant_id: uuid.UUID | None,
) -> TabularOntologyMapping | None:
    """Return the mapping ``config`` declares it replaces, after checking it may.

    Raises ``MappingValidationError`` when the declared mapping is missing,
    purged, belongs to another project, has a different identity contract or
    differently typed identity columns, or is already replaced by a different
    active mapping (two live successors would overwrite each other's entities
    on every run).
    """
    replaced_id = declared_replaced_mapping_id(config)
    if replaced_id is None:
        return None
    replaced = _visible_mapping(session, replaced_id, tenant_id=tenant_id)
    if replaced is None or replaced.project_id != datatable.project_id:
        raise MappingValidationError(
            f"{REPLACES_MAPPING_ID_KEY} {replaced_id} is not a mapping in this project."
        )
    if replaced.status == "purged":
        raise MappingValidationError(
            f"Mapping {replaced_id} was purged; it has no entities left to take over."
        )
    mismatch = replacement_mismatch(replaced.mapping_config, config)
    if mismatch is not None:
        raise MappingValidationError(
            f"{REPLACES_MAPPING_ID_KEY} requires the same {mismatch} as mapping "
            f"{replaced_id}, so each source row identifies the same entity."
        )
    if replaced.datatable_id != datatable.id:
        replaced_table = visible_scoped_row_or_none(session, DataTable, replaced.datatable_id)
        original_columns = None
        if replaced_table is not None and replaced_table.id != replaced.datatable_id:
            change = session.exec(
                select(ProjectBranchChange)
                .where(ProjectBranchChange.branch_id == current_project_branch_id())
                .where(ProjectBranchChange.project_id == datatable.project_id)
                .where(ProjectBranchChange.resource_kind == "datatable")
                .where(ProjectBranchChange.resource_id == replaced_table.id)
                .where(ProjectBranchChange.logical_resource_id == replaced.datatable_id)
                .execution_options(include_all_project_branches=True)
            ).first()
            snapshot = (change.details or {}).get("base_snapshot") if change else None
            original_columns = snapshot.get("columns") if isinstance(snapshot, dict) else None
            if not isinstance(original_columns, list) or any(
                not isinstance(column, dict) or not isinstance(column.get("name"), str)
                for column in original_columns
            ):
                raise MappingValidationError("The original table schema cannot be verified.")
        _require_matching_identity_types(
            replaced_table,
            datatable,
            identity_columns=list(config.get("identity_columns") or []),
            replaced_id=replaced_id,
            original_columns=original_columns,
        )
    for other in _replacements_of(session, replaced, statuses=_ACTIVE):
        # Re-approving the replacement on its own table supersedes it here.
        if (
            other.datatable_id == datatable.id
            and replacement_mismatch(other.mapping_config, config) is None
        ):
            continue
        raise MappingValidationError(
            f"Mapping {replaced_id} is already replaced by active mapping {other.id}; "
            f"set {REPLACES_MAPPING_ID_KEY} to {other.id} instead."
        )
    return replaced


@dataclass(frozen=True)
class ReplacedChain:
    """The inactive mappings a mapping replaces through declarations, nearest first."""

    mapping_ids: tuple[uuid.UUID, ...]
    #: Their tables other than the mapping's own, nearest first.
    datatable_ids: tuple[uuid.UUID, ...]


_CHAIN_INFO_KEY = "tabular_mapping_replaced_chain"


def replaced_chain(session: Session, mapping: TabularOntologyMapping) -> ReplacedChain:
    """Follow each declared replacement back, memoized on the session.

    The walk stops where a mapping declares none, is still active, or no
    longer shares the identity contract. A replaced mapping that never
    materialized still holds the entities its own predecessor produced, which
    is why it does not stop at one hop. Declarations are fixed at approval and
    a replaced mapping never becomes active again, so one walk per mapping and
    session serves every seam of a run, including the per-row ownership check.
    """
    memo: dict[uuid.UUID, ReplacedChain] = session.info.setdefault(_CHAIN_INFO_KEY, {})
    if mapping.id in memo:
        return memo[mapping.id]
    chain: list[TabularOntologyMapping] = []
    seen = {mapping.id}
    current = mapping
    while (replaced_id := declared_replaced_mapping_id(current.mapping_config)) is not None:
        if replaced_id in seen:
            break
        seen.add(replaced_id)
        replaced = _visible_mapping(session, replaced_id, tenant_id=mapping.tenant_id)
        if (
            replaced is None
            or replaced.project_id != mapping.project_id
            or replaced.status not in INACTIVE_MAPPING_STATUSES
            or replacement_mismatch(replaced.mapping_config, mapping.mapping_config) is not None
        ):
            break
        chain.append(replaced)
        current = replaced
    memo[mapping.id] = ReplacedChain(
        mapping_ids=tuple(replaced.id for replaced in chain),
        datatable_ids=tuple(
            dict.fromkeys(
                replaced.datatable_id
                for replaced in chain
                if replaced.datatable_id != mapping.datatable_id
            )
        ),
    )
    return memo[mapping.id]


def active_replacement(
    session: Session, mapping: TabularOntologyMapping
) -> TabularOntologyMapping | None:
    """The active mapping that replaced ``mapping``, directly or through a chain.

    A replacement may itself be re-approved on its own table without repeating
    the declaration; that newer same-table version is the answer then.
    """
    seen = {mapping.id}
    current = mapping
    while True:
        successors = _replacements_of(session, current, statuses=_ACTIVE)
        if current is not mapping:
            successors.extend(
                version
                for version in _active_versions_on_table(session, current)
                if version not in successors
            )
        if successors:
            return successors[0] if len(successors) == 1 else None
        inactive = _replacements_of(session, current, statuses=INACTIVE_MAPPING_STATUSES)
        if len(inactive) != 1 or inactive[0].id in seen:
            return None
        current = inactive[0]
        seen.add(current.id)


__all__ = [
    "INACTIVE_MAPPING_STATUSES",
    "REPLACES_MAPPING_ID_KEY",
    "active_mappings_where",
    "project_mappings_where",
    "visible_mapping",
    "ReplacedChain",
    "active_replacement",
    "declared_replaced_mapping_id",
    "declared_replacements",
    "replaced_chain",
    "replacement_mismatch",
    "validate_mapping_replacement",
]
