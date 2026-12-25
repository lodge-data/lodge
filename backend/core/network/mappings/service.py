"""Service layer for :class:`NetworkMapping` writes.

The HTTP route handlers in :mod:`backend.api.network.mapping` and the
agent control tool in
:mod:`backend.core.agent.network_mapping.tools` both need to validate
and persist draft mappings. Rather than duplicate the validation and
upsert logic, both call into this module.

Read-side helpers (graph/facets SQL) already live in
:mod:`backend.core.network.mappings.core`. This module is only the
write-side counterpart.

All functions raise :class:`NetworkMappingServiceError` on invalid
input so callers can translate to :class:`fastapi.HTTPException` or
tool-level error dicts as appropriate.
"""

from __future__ import annotations

import uuid
from typing import Any, Optional

from fastapi import HTTPException
from sqlmodel import Session

from backend.core.auth.base import AuthUser
from backend.core.auth.project_access import verify_project_access
from backend.core.network.mappings.core import (
    MappingConfigError,
    column_names,
    load_datatable,
)
from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.core.patches.json_patch import apply_patch
from backend.core.security.sql_safety import PG_IDENT_RE
from backend.models.projects.projects import get_project_tenant_id
from backend.models.tables.data_tables import DataTable
from backend.models.workspaces.network_mappings import (
    NetworkMapping,
    NetworkMappingCreate,
    NetworkMappingUpdate,
)
from backend.modules.assets import AssetKind
from backend.modules.project_branches.copy_on_write import ensure_working_copy


class NetworkMappingServiceError(ValueError):
    """Raised by service-layer functions on invalid input.

    Callers translate this to :class:`fastapi.HTTPException` (status=400)
    or a tool-level ``{"error": ...}`` dict.
    """


class NetworkMappingNotFoundError(NetworkMappingServiceError):
    """Raised when the target mapping doesn't exist or belongs to a
    different project than the caller.

    Surfaced to users as 404 / ``"mapping_not_found"`` so cross-project
    access is indistinguishable from "no such mapping".
    """


def _require_col(dt: DataTable, col: Optional[str], label: str) -> None:
    """Raise if *col* is set but not present/safe on *dt*."""
    if col is None:
        return
    if col not in column_names(dt):
        raise NetworkMappingServiceError(
            f"Column {col!r} for {label} not found on table {dt.display_name!r}"
        )
    # Defence-in-depth: every column name goes through PG_IDENT_RE before
    # it ever hits SQL text, but reject at the write path too so bad
    # data can't be stored in the first place.
    if not PG_IDENT_RE.fullmatch(col):
        raise NetworkMappingServiceError(f"Column {col!r} for {label} is not a safe SQL identifier")


def validate_mapping_columns(
    session: Session,
    project_id: uuid.UUID,
    *,
    node_table_id: uuid.UUID,
    edge_table_id: Optional[uuid.UUID],
    node_id_col: str,
    node_label_col: Optional[str],
    edge_source_col: str,
    edge_target_col: str,
    edge_weight_col: Optional[str],
    color_by_col: Optional[str],
    size_by_col: Optional[str],
    shape_by_col: Optional[str],
    filters: list[dict],
) -> None:
    """Validate every referenced column against the backing DataTables.

    Raises :class:`NetworkMappingServiceError` on the first missing or
    unsafe column.
    """
    try:
        node_dt = load_datatable(session, node_table_id, project_id, "node_table_id")
        edge_dt = (
            load_datatable(session, edge_table_id, project_id, "edge_table_id")
            if edge_table_id is not None
            else node_dt
        )
    except MappingConfigError as exc:
        raise NetworkMappingServiceError(str(exc)) from exc

    _require_col(node_dt, node_id_col, "node_id_col")
    _require_col(node_dt, node_label_col, "node_label_col")
    _require_col(node_dt, color_by_col, "color_by_col")
    _require_col(node_dt, size_by_col, "size_by_col")
    _require_col(node_dt, shape_by_col, "shape_by_col")

    _require_col(edge_dt, edge_source_col, "edge_source_col")
    _require_col(edge_dt, edge_target_col, "edge_target_col")
    _require_col(edge_dt, edge_weight_col, "edge_weight_col")

    for spec in filters:
        col = spec.get("col")
        if not isinstance(col, str):
            raise NetworkMappingServiceError("filter.col must be a string")
        if not PG_IDENT_RE.fullmatch(col):
            raise NetworkMappingServiceError(f"Filter column {col!r} is not a safe SQL identifier")
        # Filters resolve against the node table first; fall back to the
        # edge table so edge-level filters (e.g. weight ranges) work too.
        if col in column_names(node_dt):
            continue
        if col in column_names(edge_dt):
            continue
        raise NetworkMappingServiceError(f"Filter column {col!r} not found on node or edge table")


def filters_as_dicts(filters: Any) -> list[dict]:
    """Normalize the ``filters`` field (SQLModel gives us dicts or specs)."""
    out: list[dict] = []
    for spec in filters or []:
        if isinstance(spec, dict):
            out.append(spec)
        else:
            out.append(spec.model_dump())
    return out


def create_mapping(
    session: Session,
    payload: NetworkMappingCreate,
) -> NetworkMapping:
    """Create a new draft mapping after validating every column.

    Callers must verify the actor's access to ``payload.project_id``
    before calling this. The service layer does not re-check access
    because the agent tool scopes itself to a project at construction
    time through its session factory, and the HTTP layer has already
    run :func:`verify_project_access`.
    """
    filter_dicts = filters_as_dicts(payload.filters)
    validate_mapping_columns(
        session,
        payload.project_id,
        node_table_id=payload.node_table_id,
        edge_table_id=payload.edge_table_id,
        node_id_col=payload.node_id_col,
        node_label_col=payload.node_label_col,
        edge_source_col=payload.edge_source_col,
        edge_target_col=payload.edge_target_col,
        edge_weight_col=payload.edge_weight_col,
        color_by_col=payload.color_by_col,
        size_by_col=payload.size_by_col,
        shape_by_col=payload.shape_by_col,
        filters=filter_dicts,
    )

    mapping = NetworkMapping(
        project_id=payload.project_id,
        tenant_id=get_project_tenant_id(session, payload.project_id),
        display_name=payload.display_name,
        node_table_id=payload.node_table_id,
        edge_table_id=payload.edge_table_id,
        node_id_col=payload.node_id_col,
        node_label_col=payload.node_label_col,
        edge_source_col=payload.edge_source_col,
        edge_target_col=payload.edge_target_col,
        edge_weight_col=payload.edge_weight_col,
        color_by_col=payload.color_by_col,
        size_by_col=payload.size_by_col,
        shape_by_col=payload.shape_by_col,
        filters=filter_dicts,
    )
    session.add(mapping)
    session.commit()
    session.refresh(mapping)
    return mapping


def load_mapping_with_access(
    session: Session,
    mapping_id: uuid.UUID,
    *,
    actor: AuthUser | None = None,
    expected_project_id: uuid.UUID | None = None,
) -> NetworkMapping:
    """Fetch a mapping and enforce access.

    Either ``actor`` or ``expected_project_id`` must be provided:

    - When ``actor`` is given, the mapping's project is checked via
      :func:`verify_project_access` and the function raises
      :class:`NetworkMappingNotFoundError` on any mismatch.
    - When ``expected_project_id`` is given (e.g. the agent tool already
      scoped itself to a project), the function verifies the mapping
      belongs to that project and raises
      :class:`NetworkMappingNotFoundError` otherwise.
    """
    # Resolve through the branch working copy so a mapping already forked into
    # the checked-out branch is loaded (and subsequently edited) as the branch's
    # row, not as the stale Main row it was forked from.
    mapping: NetworkMapping | None = visible_scoped_row_or_none(
        session, NetworkMapping, mapping_id
    )
    if mapping is None:
        raise NetworkMappingNotFoundError("Mapping not found")

    if actor is not None:
        try:
            verify_project_access(
                session,
                mapping.project_id,
                actor,
                capability="asset.read.content",
            )
        except HTTPException as exc:
            if exc.status_code != 404:
                raise
            raise NetworkMappingNotFoundError("Mapping not found")

    if expected_project_id is not None and mapping.project_id != expected_project_id:
        # Cross-project access is surfaced as "not found" so the caller
        # can't distinguish "in another project" from "doesn't exist".
        raise NetworkMappingNotFoundError("Mapping not found")

    return mapping


def update_mapping(
    session: Session,
    mapping: NetworkMapping,
    payload: NetworkMappingUpdate,
    *,
    actor_id: uuid.UUID | None = None,
) -> NetworkMapping:
    """Apply a validated partial update to an existing mapping."""
    updates = payload.model_dump(exclude_unset=True)

    if "filters" in updates and updates["filters"] is not None:
        updates["filters"] = filters_as_dicts(updates["filters"])

    # Re-validate against the post-merge state so a partial patch
    # (e.g. changing only node_id_col) is checked against the
    # currently-stored tables, not stale fields.
    merged = {
        "node_table_id": updates.get("node_table_id", mapping.node_table_id),
        "edge_table_id": updates.get("edge_table_id", mapping.edge_table_id),
        "node_id_col": updates.get("node_id_col", mapping.node_id_col),
        "node_label_col": updates.get("node_label_col", mapping.node_label_col),
        "edge_source_col": updates.get("edge_source_col", mapping.edge_source_col),
        "edge_target_col": updates.get("edge_target_col", mapping.edge_target_col),
        "edge_weight_col": updates.get("edge_weight_col", mapping.edge_weight_col),
        "color_by_col": updates.get("color_by_col", mapping.color_by_col),
        "size_by_col": updates.get("size_by_col", mapping.size_by_col),
        "shape_by_col": updates.get("shape_by_col", mapping.shape_by_col),
        "filters": updates.get("filters", mapping.filters or []),
    }
    validate_mapping_columns(session, mapping.project_id, **merged)

    # Editing a Main-owned mapping from a checked-out branch used to reach the
    # flush guard and fail with "cannot mutate a Main resource from this
    # branch", after validation had already passed. Fork first so the patch
    # lands on a branch-owned copy.
    mapping = ensure_working_copy(
        session,
        mapping,
        resource_kind=AssetKind.NETWORK_MAPPING.value,
        display_name=mapping.display_name,
        actor_id=actor_id,
    )
    apply_patch(mapping, updates, allowed_fields=set(NetworkMappingUpdate.model_fields))
    session.add(mapping)
    session.commit()
    session.refresh(mapping)
    return mapping


__all__ = [
    "NetworkMappingNotFoundError",
    "NetworkMappingServiceError",
    "create_mapping",
    "filters_as_dicts",
    "load_mapping_with_access",
    "update_mapping",
    "validate_mapping_columns",
]
