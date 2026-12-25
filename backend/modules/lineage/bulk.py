"""Bulk helpers for prevalidated lineage edge rows."""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping, Sequence
from typing import Any, TypeVar, cast

from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlmodel import Session, col, select

from backend.core.io.postgres_copy import copy_insert_values
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.models.assets.edges import AssetEdge
from backend.models.base import utcnow
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind, model_for
from backend.modules.lineage.service.tenant_scope import require_lineage_tenant_id

_ASSET_EDGE_DEDUP_KEYS = [
    "tenant_id",
    "project_branch_id",
    "upstream_kind",
    "upstream_id",
    "downstream_kind",
    "downstream_id",
    "edge_type",
    "locator",
    "downstream_locator",
]
_INSERT_CHUNK_SIZE = 5000
_T = TypeVar("_T")


def record_asset_edges_bulk(
    session: Session,
    *,
    values: Sequence[Mapping[str, Any]],
) -> int:
    """Idempotently insert prevalidated ``asset_edges`` rows in one statement."""
    if not values:
        return 0
    rows = [
        _validated_asset_edge_value(value, operation="record_asset_edges_bulk") for value in values
    ]
    _validate_asset_edge_endpoints(session, rows, operation="record_asset_edges_bulk")
    insert_stmt = pg_insert(AssetEdge).values(rows)
    upsert_stmt = insert_stmt.on_conflict_do_update(
        index_elements=_ASSET_EDGE_DEDUP_KEYS,
        set_={"edge_type": insert_stmt.excluded.edge_type},
    )
    session.execute(upsert_stmt)
    return len(values)


def insert_asset_edges_bulk(
    session: Session,
    *,
    values: Sequence[Mapping[str, Any]],
) -> int:
    """Insert prevalidated ``asset_edges`` rows when the caller knows they are new."""
    if not values:
        return 0
    table = cast(Any, AssetEdge).__table__
    rows = [
        _validated_asset_edge_value(value, operation="insert_asset_edges_bulk") for value in values
    ]
    _validate_asset_edge_endpoints(session, rows, operation="insert_asset_edges_bulk")
    for chunk in _chunks(rows, _INSERT_CHUNK_SIZE):
        copy_insert_values(
            session,
            table=table,
            values=[_copy_insert_asset_edge_value(value) for value in chunk],
        )
    return len(values)


def _validated_asset_edge_value(
    value: Mapping[str, Any],
    *,
    operation: str,
) -> dict[str, Any]:
    row = dict(value)
    row.setdefault("project_branch_id", current_project_branch_id())
    tenant_id = row.get("tenant_id")
    row["tenant_id"] = (
        require_lineage_tenant_id(tenant_id, operation=operation) if tenant_id is not None else None
    )
    return row


def _validate_asset_edge_endpoints(
    session: Session,
    rows: Sequence[Mapping[str, Any]],
    *,
    operation: str,
) -> None:
    refs: dict[AssetKind, set[uuid.UUID]] = {}
    for row in rows:
        for kind_key, id_key in (
            ("upstream_kind", "upstream_id"),
            ("downstream_kind", "downstream_id"),
        ):
            kind = AssetKind(str(row[kind_key]))
            refs.setdefault(kind, set()).add(_coerce_uuid(row[id_key]))

    scopes_by_ref: dict[
        tuple[AssetKind, uuid.UUID],
        tuple[uuid.UUID, uuid.UUID | None],
    ] = {}
    for kind, ids in refs.items():
        model = model_for(kind)
        model_any = cast(Any, model)
        fetched = session.exec(select(model).where(col(model_any.id).in_(ids))).all()
        for asset in fetched:
            asset_id = getattr(asset, "id")
            scope = _asset_scope(session, asset, operation=operation)
            if scope is not None:
                scopes_by_ref[(kind, asset_id)] = scope

    for row in rows:
        upstream_ref = (
            AssetKind(str(row["upstream_kind"])),
            _coerce_uuid(row["upstream_id"]),
        )
        downstream_ref = (
            AssetKind(str(row["downstream_kind"])),
            _coerce_uuid(row["downstream_id"]),
        )
        upstream_scope = scopes_by_ref.get(upstream_ref)
        downstream_scope = scopes_by_ref.get(downstream_ref)
        if upstream_scope is None or downstream_scope is None:
            raise ValueError(f"{operation} requires existing endpoint assets")
        upstream_project_id, upstream_tenant_id = upstream_scope
        downstream_project_id, downstream_tenant_id = downstream_scope
        if upstream_tenant_id != downstream_tenant_id:
            raise ValueError(f"{operation} endpoint tenant scopes differ")
        if upstream_project_id != downstream_project_id:
            raise ValueError(f"{operation} endpoints resolve to different projects")
        endpoint_tenant_id = upstream_tenant_id
        row_tenant_id = row.get("tenant_id")
        if row_tenant_id is None:
            if endpoint_tenant_id is not None:
                raise ValueError(f"{operation} endpoint tenant does not match row tenant_id")
            continue
        if endpoint_tenant_id != row_tenant_id:
            raise ValueError(f"{operation} endpoint tenant does not match row tenant_id")


def _asset_scope(
    session: Session,
    asset: Any,
    *,
    operation: str,
) -> tuple[uuid.UUID, uuid.UUID | None] | None:
    if isinstance(asset, Project):
        return asset.id, asset.tenant_id
    project_id = getattr(asset, "project_id", None)
    if project_id is None:
        return None
    project = session.get(Project, project_id)
    if project is None:
        return None
    asset_tenant_id = getattr(asset, "tenant_id", None)
    if asset_tenant_id is not None and asset_tenant_id != project.tenant_id:
        raise ValueError(f"{operation} endpoint tenant does not match endpoint project")
    return project.id, project.tenant_id


def _coerce_uuid(value: Any) -> uuid.UUID:
    return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))


def _copy_insert_asset_edge_value(value: Mapping[str, Any]) -> dict[str, Any]:
    row = dict(value)
    now = utcnow()
    row.setdefault("id", uuid.uuid4())
    row.setdefault("created_at", now)
    row.setdefault("updated_at", now)
    return row


def _chunks(values: Iterable[_T], size: int) -> Iterable[list[_T]]:
    batch: list[_T] = []
    for value in values:
        batch.append(value)
        if len(batch) >= size:
            yield batch
            batch = []
    if batch:
        yield batch
