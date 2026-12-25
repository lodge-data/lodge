"""Ownership manifests for the legacy tenant-storage migration.

Each collector walks the database rows that reference object keys and returns
one :class:`LegacyTenantObject` per referenced key, owned by that row's tenant
or tenantless project. Every query reads all project branches: a branch row's
blob is as unreadable as Main's when it sits at a flat key.

A row whose key falls outside its owner's namespace, or whose tenant disagrees
with its project's tenant, is returned with a ``rejection`` instead of raising,
so one inconsistent row is reported without blocking every other owner.

Network-graph projection artifacts, public-graph artifacts and entity-resolution
checkpoints are deliberately absent: each is a cache whose reader treats a
missing blob as a miss and rebuilds it.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Callable, Iterable
from typing import Any

from sqlalchemy import select as sa_select
from sqlmodel import Session, col, select

from backend.models.assets.avatars import AssetAvatar
from backend.models.assets.versions import AssetVersion
from backend.models.file_asset import FileAsset
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import STORAGE_FORMAT_ICEBERG, DataTable
from backend.models.tables.files import DataTableFile
from backend.models.tables.transactions import DataTableTransaction
from backend.models.tenants.tenants import Tenant
from backend.models.workspaces.thumbnails import WorkspaceThumbnail
from backend.modules.assets.types import AssetKind
from backend.modules.object_storage.legacy_tenant_migration import (
    CATEGORY_ASSET_AVATARS,
    CATEGORY_DATATABLES,
    CATEGORY_FILES,
    CATEGORY_TENANT_LOGOS,
    CATEGORY_WORKSPACE_THUMBNAILS,
    LEGACY_OBJECT_CATEGORIES,
    LegacyTenantObject,
)
from backend.modules.tenants.branding import BRANDING_KEY

_UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
_PARQUET = "application/vnd.apache.parquet"


def referenced_legacy_objects(
    session: Session,
    *,
    categories: Iterable[str] = LEGACY_OBJECT_CATEGORIES,
    project_id: uuid.UUID | None = None,
) -> list[LegacyTenantObject]:
    """Load the ownership manifest for ``categories``.

    ``project_id`` narrows project-owned categories to one project. Tenant
    logos belong to no project, so a project-narrowed run omits them.
    """

    collectors: dict[str, Callable[[Session, uuid.UUID | None], list[LegacyTenantObject]]] = {
        CATEGORY_TENANT_LOGOS: _tenant_logo_objects,
        CATEGORY_WORKSPACE_THUMBNAILS: _workspace_thumbnail_objects,
        CATEGORY_ASSET_AVATARS: _asset_avatar_objects,
        CATEGORY_FILES: _file_objects,
        CATEGORY_DATATABLES: _datatable_objects,
    }
    objects: list[LegacyTenantObject] = []
    for category in categories:
        collector = collectors.get(category)
        if collector is None:
            raise ValueError(f"unknown legacy object category {category!r}")
        objects.extend(_dedupe(collector(session, project_id)))
    return objects


def _tenant_logo_objects(
    session: Session, project_id: uuid.UUID | None
) -> list[LegacyTenantObject]:
    if project_id is not None:
        return []
    objects = []
    for tenant_id, settings_json in session.exec(select(Tenant.id, Tenant.settings_json)).all():
        branding = (settings_json or {}).get(BRANDING_KEY)
        content_type = branding.get("logo_content_type") if isinstance(branding, dict) else None
        if not content_type:
            continue
        objects.append(
            LegacyTenantObject(
                category=CATEGORY_TENANT_LOGOS,
                tenant_id=tenant_id,
                project_id=None,
                owner_id=tenant_id,
                object_key=f"tenant-logos/{tenant_id}",
                content_type=str(content_type),
            )
        )
    return objects


def _workspace_thumbnail_objects(
    session: Session, project_id: uuid.UUID | None
) -> list[LegacyTenantObject]:
    rows = _project_rows(
        session,
        sa_select(
            col(WorkspaceThumbnail.id),
            col(WorkspaceThumbnail.tenant_id),
            col(WorkspaceThumbnail.project_id),
            col(WorkspaceThumbnail.workspace_kind),
            col(WorkspaceThumbnail.workspace_id),
            col(WorkspaceThumbnail.object_key),
            col(WorkspaceThumbnail.content_type),
        ),
        WorkspaceThumbnail.project_id,
        project_id,
    )
    project_tenants = _project_tenants(session, (row.project_id for row in rows))
    return [
        _owned(
            CATEGORY_WORKSPACE_THUMBNAILS,
            owner_id=row.id,
            tenant_id=row.tenant_id,
            project_id=row.project_id,
            object_key=row.object_key,
            content_type=row.content_type,
            project_tenants=project_tenants,
            # An operator restore stores a capture one segment under the
            # workspace's own key (``.../<workspace_id>/restored-<uuid>``).
            key_ok=re.fullmatch(
                rf"workspace-thumbnails/{re.escape(str(row.tenant_id))}/"
                rf"{re.escape(row.workspace_kind)}/{row.workspace_id}(?:/[^/]+)?",
                row.object_key,
            )
            is not None,
        )
        for row in rows
    ]


def _asset_avatar_objects(
    session: Session, project_id: uuid.UUID | None
) -> list[LegacyTenantObject]:
    rows = _project_rows(
        session,
        sa_select(
            col(AssetAvatar.id),
            col(AssetAvatar.tenant_id),
            col(AssetAvatar.project_id),
            col(AssetAvatar.asset_kind),
            col(AssetAvatar.asset_id),
            col(AssetAvatar.object_key),
            col(AssetAvatar.content_type),
        ),
        AssetAvatar.project_id,
        project_id,
    )
    project_tenants = _project_tenants(session, (row.project_id for row in rows))
    objects = []
    for row in rows:
        # A promoted branch avatar keeps its branch key, so the branch segment
        # is optional and need not name the row's current branch.
        pattern = (
            rf"asset-avatars/{re.escape(str(row.tenant_id or 'shared'))}/"
            rf"(?:branches/{_UUID}/)?{re.escape(row.asset_kind)}/{row.asset_id}"
        )
        item = _owned(
            CATEGORY_ASSET_AVATARS,
            owner_id=row.id,
            tenant_id=row.tenant_id,
            project_id=row.project_id,
            object_key=row.object_key,
            content_type=row.content_type,
            project_tenants=project_tenants,
            key_ok=re.fullmatch(pattern, row.object_key) is not None,
        )
        if row.tenant_id is None and item.rejection is None:
            # Avatar reads bind only a tenant scope, so a tenantless-project
            # copy would still be unreadable.
            item = _reject(item, "avatar storage requires a tenant-owned avatar")
        objects.append(item)
    return objects


def _file_objects(session: Session, project_id: uuid.UUID | None) -> list[LegacyTenantObject]:
    files = _project_rows(
        session,
        sa_select(
            col(FileAsset.id),
            col(FileAsset.tenant_id),
            col(FileAsset.project_id),
            col(FileAsset.blob_key),
            col(FileAsset.content_type),
        ),
        FileAsset.project_id,
        project_id,
    )
    project_tenants = _project_tenants(session, (row.project_id for row in files))
    objects = [
        _file_object(
            row.id, row.tenant_id, row.project_id, row.blob_key, row.content_type, project_tenants
        )
        for row in files
        if row.blob_key and row.blob_key != "pending"
    ]
    # Revised files keep their earlier revisions at the key the AssetVersion
    # snapshot recorded; ownership is the live file row's, not the snapshot's.
    file_by_id = {row.id: row for row in files}
    versions = session.exec(
        select(AssetVersion.asset_id, AssetVersion.tenant_id, AssetVersion.snapshot)
        .where(col(AssetVersion.asset_kind) == AssetKind.FILE.value)
        .execution_options(include_all_project_branches=True)
    ).all()
    for asset_id, version_tenant_id, snapshot in versions:
        owner = file_by_id.get(asset_id)
        blob_key = (snapshot or {}).get("blob_key")
        if owner is None or not isinstance(blob_key, str) or not blob_key:
            continue
        item = _file_object(
            owner.id,
            owner.tenant_id,
            owner.project_id,
            blob_key,
            (snapshot or {}).get("content_type") or owner.content_type,
            project_tenants,
        )
        if version_tenant_id != owner.tenant_id and item.rejection is None:
            item = _reject(item, "asset version tenant does not match its file")
        objects.append(item)
    return objects


def _file_object(
    file_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    blob_key: str,
    content_type: str | None,
    project_tenants: dict[uuid.UUID, uuid.UUID | None],
) -> LegacyTenantObject:
    return _owned(
        CATEGORY_FILES,
        owner_id=file_id,
        tenant_id=tenant_id,
        project_id=project_id,
        object_key=blob_key,
        content_type=content_type,
        project_tenants=project_tenants,
        key_ok=re.fullmatch(rf"files/{project_id}/{_UUID}(?:\.v\d+)?\.bin", blob_key) is not None,
    )


def _datatable_objects(session: Session, project_id: uuid.UUID | None) -> list[LegacyTenantObject]:
    tables = _project_rows(
        session,
        sa_select(
            col(DataTable.id),
            col(DataTable.tenant_id),
            col(DataTable.project_id),
            col(DataTable.archived_parquet_key),
            col(DataTable.storage_format),
        ),
        DataTable.project_id,
        project_id,
    )
    table_by_id = {row.id: row for row in tables}
    project_tenants = _project_tenants(session, (row.project_id for row in tables))
    keys: list[tuple[Any, str]] = [
        (row, row.archived_parquet_key) for row in tables if row.archived_parquet_key
    ]
    if table_by_id:
        for datatable_id, parquet_key, delta_key in session.exec(
            select(
                DataTableTransaction.datatable_id,
                DataTableTransaction.parquet_object_key,
                DataTableTransaction.delta_object_key,
            )
            .where(col(DataTableTransaction.datatable_id).in_(list(table_by_id)))
            .execution_options(include_all_project_branches=True)
        ).all():
            table = table_by_id[datatable_id]
            if table.storage_format != STORAGE_FORMAT_ICEBERG:
                keys.append((table, parquet_key))
            if delta_key:
                keys.append((table, delta_key))
        for datatable_id, parquet_key in session.exec(
            select(DataTableFile.datatable_id, DataTableFile.parquet_object_key)
            .where(col(DataTableFile.datatable_id).in_(list(table_by_id)))
            .execution_options(include_all_project_branches=True)
        ).all():
            keys.append((table_by_id[datatable_id], parquet_key))
    objects = []
    for table, object_key in keys:
        if not object_key or object_key.startswith("iceberg://"):
            continue
        # A merge moves a branch table's file entries onto Main's table, so a
        # table may reference another table's blobs inside its own project.
        pattern = (
            rf"datatables/{table.project_id}/{_UUID}"
            rf"(?:\.parquet|/transactions/[^/]+\.parquet|/archives/{_UUID}\.parquet)"
        )
        item = _owned(
            CATEGORY_DATATABLES,
            owner_id=table.id,
            tenant_id=table.tenant_id,
            project_id=table.project_id,
            object_key=object_key,
            content_type=_PARQUET,
            project_tenants=project_tenants,
            key_ok=re.fullmatch(pattern, object_key) is not None,
        )
        if table.tenant_id is None and item.rejection is None:
            # Tenant-scoped DataTable reads refuse a tenantless table outright,
            # so a tenantless-project copy would still be unreadable.
            item = _reject(item, "tenant-scoped DataTable storage requires a tenant-owned table")
        objects.append(item)
    return objects


def _project_rows(
    session: Session,
    statement: Any,
    project_column: Any,
    project_id: uuid.UUID | None,
) -> list[Any]:
    if project_id is not None:
        statement = statement.where(col(project_column) == project_id)
    return list(
        session.execute(statement.execution_options(include_all_project_branches=True)).all()
    )


def _project_tenants(
    session: Session, project_ids: Iterable[uuid.UUID | None]
) -> dict[uuid.UUID, uuid.UUID | None]:
    wanted = {project_id for project_id in project_ids if project_id is not None}
    if not wanted:
        return {}
    return dict(
        session.exec(select(Project.id, Project.tenant_id).where(col(Project.id).in_(wanted))).all()
    )


def _owned(
    category: str,
    *,
    owner_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID | None,
    object_key: str,
    content_type: str | None,
    project_tenants: dict[uuid.UUID, uuid.UUID | None],
    key_ok: bool,
) -> LegacyTenantObject:
    rejection = None
    if not key_ok:
        rejection = "row references an object outside its owner's storage namespace"
    elif project_id is not None and project_id not in project_tenants:
        rejection = "row's owning project does not exist"
    elif project_id is not None and project_tenants[project_id] != tenant_id:
        rejection = "row tenant does not match its owning project"
    elif tenant_id is None and project_id is None:
        rejection = "row has neither a tenant nor a project owner"
    return LegacyTenantObject(
        category=category,
        tenant_id=tenant_id,
        project_id=project_id,
        owner_id=owner_id,
        object_key=object_key,
        content_type=content_type,
        rejection=rejection,
    )


def _reject(item: LegacyTenantObject, reason: str) -> LegacyTenantObject:
    return LegacyTenantObject(
        category=item.category,
        tenant_id=item.tenant_id,
        project_id=item.project_id,
        owner_id=item.owner_id,
        object_key=item.object_key,
        content_type=item.content_type,
        rejection=reason,
    )


def _dedupe(objects: list[LegacyTenantObject]) -> list[LegacyTenantObject]:
    """One copy per physical destination; every rejected reference is kept."""

    unique: dict[tuple[Any, ...], LegacyTenantObject] = {}
    for item in objects:
        if item.rejection is not None:
            key: tuple[Any, ...] = ("rejected", item.owner_id, item.object_key)
        else:
            scope = item.tenant_id if item.tenant_id is not None else ("project", item.project_id)
            key = (scope, item.object_key)
        unique.setdefault(key, item)
    return sorted(unique.values(), key=lambda item: (str(item.tenant_id), item.object_key))


__all__ = ["referenced_legacy_objects"]
