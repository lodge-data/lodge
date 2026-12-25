"""Data table schema history, drift, and override routes."""

from __future__ import annotations

import logging
import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    verify_project_access,
    verify_project_capability,
    verify_project_export_controls,
)
from backend.core.auth.base import AuthUser
from backend.core.tables.ingestion.branching import (
    branch_for_table_write,
    require_branch_owned_table,
    visible_table_or_none,
)
from backend.models.tables.data_tables import DataTableRead

router = APIRouter()
logger = logging.getLogger(__name__)


@router.get("/{table_id}/schema-history")
def get_schema_history(
    table_id: uuid.UUID,
    limit: int = Query(default=50, ge=1, le=500),
    user: AuthUser = Depends(get_current_user),
) -> dict:
    """Return every snapshot for a datatable newest-first plus the
    diff between each snapshot and the one before it.

    Shape::

        {
          "snapshots": [
            {"id", "captured_at", "schema": [...],
             "diff": {"added": [...], "removed": [...], "type_changed": [...]}}
          ]
        }

    The oldest snapshot (``before=None``) always diffs-as-added, so
    the zero-point row reads as "here's the initial shape" in the
    UI's timeline.
    """
    from backend.modules.schema_history import diff_schemas, snapshots_for_datatable

    with get_session() as session:
        dt = visible_table_or_none(session, table_id)
        if dt is None:
            raise HTTPException(status_code=404, detail="Table not found")
        project = verify_project_access(
            session, dt.project_id, user, capability="asset.read.metadata"
        )
        verify_project_export_controls(
            session,
            dt.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )

        snapshots = snapshots_for_datatable(
            session,
            datatable_id=table_id,
            tenant_id=project.tenant_id,
            limit=limit,
        )
        # Walk from oldest to newest so the diff sees the right
        # "before"; then reverse for the newest-first response shape
        # the UI expects.
        ordered = list(reversed(snapshots))
        out: list[dict] = []
        prev: list[dict] | None = None
        for snap in ordered:
            diff = diff_schemas(prev, snap.schema_snapshot)
            out.append(
                {
                    "id": str(snap.id),
                    "captured_at": snap.captured_at.isoformat(),
                    "schema": snap.schema_snapshot,
                    "diff": {
                        "added": diff.added,
                        "removed": diff.removed,
                        "type_changed": diff.type_changed,
                    },
                }
            )
            prev = snap.schema_snapshot
        # Newest-first for the UI.
        out.reverse()
        return {"snapshots": out}


@router.get("/{table_id}/drift")
def get_schema_drift(
    table_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> dict:
    """Return ``{expected, current, diff}`` for a datatable.

    When ``expected_schema`` is NULL: ``expected`` is null and
    ``diff`` is null — no drift signal. Otherwise the diff shape
    mirrors the schema-history endpoint.
    """
    from backend.modules.schema_history import schema_drift

    with get_session() as session:
        dt = visible_table_or_none(session, table_id)
        if dt is None:
            raise HTTPException(status_code=404, detail="Table not found")
        verify_project_access(session, dt.project_id, user, capability="asset.read.metadata")
        verify_project_export_controls(
            session,
            dt.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )
        diff = schema_drift(dt)
        # Hide internal columns from the schema-drift surface
        # so operators don't see ``__row_id`` show up under "added".
        from backend.core.tables.duckdb.spatial import INTERNAL_GEOM_BOUNDS_COLUMNS
        from backend.core.tables.ingestion.core import is_internal_column

        visible_current = [
            c
            for c in (dt.columns or [])
            if isinstance(c, dict)
            and not is_internal_column(c.get("name", ""))
            # The materialized geometry envelope is Lodge's own bookkeeping,
            # not a column anybody added, so it must never surface as schema
            # drift. Filtered explicitly here as well because ``is_internal_
            # column`` is owned by the ingest layer and this surface must not
            # depend on the two lists having been widened together.
            and c.get("name") not in INTERNAL_GEOM_BOUNDS_COLUMNS
        ]
        return {
            "expected": dt.expected_schema,
            "current": visible_current,
            "diff": None
            if diff is None
            else {
                "added": diff.added,
                "removed": diff.removed,
                "type_changed": diff.type_changed,
            },
        }


class _ExpectedSchemaBody(BaseModel):
    expected_schema: Optional[list[dict]] = None


@router.put("/{table_id}/expected-schema", response_model=DataTableRead)
def set_expected_schema(
    table_id: uuid.UUID,
    body: _ExpectedSchemaBody,
    user: AuthUser = Depends(get_current_user),
) -> DataTableRead:
    """Pin (or clear) the canonical column list for a datatable.

    Passing ``expected_schema=null`` clears the pin so the table
    stops emitting drift events."""
    with get_session() as session:
        dt = visible_table_or_none(session, table_id)
        if dt is None:
            raise HTTPException(status_code=404, detail="Table not found")
        verify_project_access(session, dt.project_id, user, capability="asset.read.content")
        verify_project_capability(session, dt.project_id, user, "asset.write.content")
        verify_project_export_controls(
            session,
            dt.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_MATERIALIZE,
        )
        branch = branch_for_table_write(session, project_id=dt.project_id)
        try:
            dt = require_branch_owned_table(
                session, branch, dt, action="change its expected schema"
            )
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        dt.expected_schema = body.expected_schema
        session.add(dt)
        session.commit()
        session.refresh(dt)
        return DataTableRead.model_validate(dt)


# ---------------------------------------------------------------------------
# Operator type overrides
# ---------------------------------------------------------------------------


def _assert_single_geometry_column(
    columns: Optional[list[dict]],
    override_map: dict[str, str],
) -> None:
    """A datatable may declare at most one GEOMETRY column.

    Not an arbitrary restriction. The spatial prefilter needs the geometry's
    envelope materialized as flat DOUBLE columns so Parquet row-group
    statistics can prune before any ``ST_`` call, and ``is_internal_column``
    is a closed set of literal names rather than a prefix predicate. One
    geometry column keeps those four bounds names statically enumerable; a
    per-column naming scheme could not be expressed through that closed set
    and would leak into ``SELECT *``, schema snapshots and exports.

    Both offending columns are named in the error: an operator who just
    declared the second one needs to know which existing column already
    holds the role.
    """

    from backend.core.tables.duckdb.spatial import GEOMETRY_COLUMN_TYPE

    declared = {
        str(column["name"]): str(column.get("type", "")).upper()
        for column in columns or []
        if isinstance(column, dict) and column.get("name")
    }
    declared.update({name: value.upper() for name, value in override_map.items()})
    geometry_columns = sorted(
        name for name, value in declared.items() if value == GEOMETRY_COLUMN_TYPE
    )
    if len(geometry_columns) > 1:
        raise HTTPException(
            status_code=422,
            detail=(
                "a datatable may declare at most one GEOMETRY column; "
                f"{geometry_columns[0]!r} and {geometry_columns[1]!r} both claim it"
            ),
        )


class _SchemaOverride(BaseModel):
    """One column override entry. ``type`` is restricted to the
    allowlist enforced server-side; the request is rejected at
    422 before the override hits the DB if a caller submits an
    unrecognised type, so we can't ever store DDL we'd then
    interpolate into ``CREATE TABLE``."""

    column: str = Field(min_length=1, max_length=128)
    type: str = Field(min_length=1, max_length=32)


class _SchemaOverridesBody(BaseModel):
    """PATCH body. Empty list / null clears the override map and
    next ingest falls back to pure inference."""

    overrides: Optional[list[_SchemaOverride]] = None


@router.patch("/{table_id}/schema", response_model=DataTableRead)
def patch_table_schema_overrides(
    table_id: uuid.UUID,
    body: _SchemaOverridesBody,
    user: AuthUser = Depends(get_current_user),
) -> DataTableRead:
    """Set per-column type overrides applied on the next transaction.

    Today's ``_detect_pg_type`` infers from the pandas dtype — one
    stray malformed cell turns an integer column into TEXT and the
    operator has no recovery path without hand-editing rows. This
    endpoint lets the operator pin the intended type ("score is
    DOUBLE PRECISION even though one row was 'N/A'") and the next
    ingest applies it via a column-level cast in the worker.

    The override does NOT touch the live projection's existing
    column types — those only change when the next transaction
    rebuilds the table. Clearing the overrides (``overrides=null``
    or ``overrides=[]``) reverts to pure inference on the next
    materialization.
    """
    from backend.core.tables.ingestion.core import ALLOWED_OVERRIDE_TYPES

    with get_session() as session:
        dt = visible_table_or_none(session, table_id)
        if dt is None:
            raise HTTPException(status_code=404, detail="Table not found")
        verify_project_access(session, dt.project_id, user, capability="asset.read.content")
        verify_project_capability(session, dt.project_id, user, "asset.write.content")
        verify_project_export_controls(
            session,
            dt.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_MATERIALIZE,
        )
        branch = branch_for_table_write(session, project_id=dt.project_id)
        try:
            dt = require_branch_owned_table(session, branch, dt, action="change its schema")
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

        if not body.overrides:
            dt.schema_overrides = None
        else:
            override_map: dict[str, str] = {}
            known_columns = {c["name"] for c in dt.columns}
            for entry in body.overrides:
                if entry.column not in known_columns:
                    raise HTTPException(
                        status_code=422,
                        detail=f"Unknown column: {entry.column!r}",
                    )
                normalized_type = entry.type.upper().strip()
                if normalized_type not in ALLOWED_OVERRIDE_TYPES:
                    raise HTTPException(
                        status_code=422,
                        detail=(
                            f"Type {entry.type!r} not in allowlist: "
                            f"{sorted(ALLOWED_OVERRIDE_TYPES)}"
                        ),
                    )
                override_map[entry.column] = normalized_type
            _assert_single_geometry_column(dt.columns, override_map)
            dt.schema_overrides = override_map

        session.add(dt)
        session.commit()
        session.refresh(dt)
        return DataTableRead.model_validate(dt)
