"""Ownership and encryption tests for the legacy tenant-storage migration."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from cryptography.fernet import Fernet
from sqlmodel import Session

from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.assets.avatars import AssetAvatar
from backend.models.assets.versions import AssetVersion
from backend.models.file_asset import FileAsset
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.files import DataTableFile
from backend.models.tables.transactions import (
    TRANSACTION_TYPE_SNAPSHOT,
    DataTableTransaction,
)
from backend.models.tenants.tenants import Tenant
from backend.models.workspaces.thumbnails import WorkspaceThumbnail
from backend.modules.object_storage.base import ObjectStorageError
from backend.modules.object_storage.cipher import ChunkedAesGcmCipher, FernetCipher
from backend.modules.object_storage.encrypted import EncryptingBackend
from backend.modules.object_storage.legacy_tenant_migration import (
    CATEGORY_ASSET_AVATARS,
    CATEGORY_DATATABLES,
    CATEGORY_FILES,
    CATEGORY_TENANT_LOGOS,
    CATEGORY_WORKSPACE_THUMBNAILS,
    LegacyTenantObject,
    migrate_legacy_object_list,
    unmetered_migration_storage,
)
from backend.modules.object_storage.legacy_tenant_references import referenced_legacy_objects
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.modules.object_storage.metering import MeteredStorageBackend
from backend.modules.object_storage.quota import ResourceStorageQuotaBackend
from backend.modules.object_storage.tenant_scoped import (
    TenantScopedBackend,
    project_storage_scope,
)
from backend.modules.tenants.branding import BRANDING_KEY


@pytest.fixture
def storage(tmp_path) -> tuple[EncryptingBackend, TenantScopedBackend]:
    encryption_key = Fernet.generate_key().decode("ascii")
    encrypted = EncryptingBackend(
        LocalFilesystemBackend(tmp_path),
        ChunkedAesGcmCipher(encryption_key, legacy_cipher=FernetCipher(encryption_key)),
    )
    return encrypted, TenantScopedBackend(encrypted)


def _manifest(db_session: Session, categories: list[str], **kwargs) -> list[LegacyTenantObject]:
    with Session(db_session.get_bind()) as ownership_session:
        return referenced_legacy_objects(ownership_session, categories=categories, **kwargs)


def _table(project: Project, **overrides) -> DataTable:
    values = {
        "tenant_id": project.tenant_id,
        "project_id": project.id,
        "display_name": "Legacy rows",
        "pg_table_name": f"data_{uuid.uuid4().hex[:12]}_legacy_rows",
        "columns": [{"name": "value", "type": "TEXT"}],
        "row_count": 1,
        "source_filename": "legacy.csv",
    }
    values.update(overrides)
    return DataTable(**values)


def _transaction(table: DataTable, key: str) -> DataTableTransaction:
    return DataTableTransaction(
        tenant_id=table.tenant_id,
        project_branch_id=table.project_branch_id,
        datatable_id=table.id,
        transaction_type=TRANSACTION_TYPE_SNAPSHOT,
        parquet_object_key=key,
        row_count=1,
        committed_at=datetime.now(timezone.utc),
        schema_snapshot=table.columns,
        idempotency_key=f"legacy-migration-{uuid.uuid4()}",
    )


def test_migration_reencrypts_flat_datatable_blob_for_owned_tenant(
    db_session, project: Project, storage
) -> None:
    encrypted, scoped = storage
    table = _table(project)
    db_session.add(table)
    db_session.flush()
    key = f"datatables/{project.id}/{table.id}/transactions/legacy.parquet"
    db_session.add(_transaction(table, key))
    db_session.commit()
    encrypted.put(key, b"legacy parquet bytes")

    objects = _manifest(db_session, [CATEGORY_DATATABLES], project_id=project.id)

    dry_run = migrate_legacy_object_list(objects, backend=scoped, apply=False)
    assert dry_run["legacy_available"] == 1
    assert dry_run["categories"][CATEGORY_DATATABLES]["legacy_available"] == 1
    with tenant_scope(project.tenant_id):
        assert scoped.exists(key) is False

    applied = migrate_legacy_object_list(objects, backend=scoped, apply=True)
    assert applied["migrated"] == 1
    assert applied["failed"] == 0
    with tenant_scope(project.tenant_id):
        assert scoped.get(key) == b"legacy parquet bytes"
    # The flat source is never deleted.
    assert encrypted.get(key) == b"legacy parquet bytes"

    rerun = migrate_legacy_object_list(objects, backend=scoped, apply=True)
    assert rerun["already_scoped"] == 1
    assert rerun["migrated"] == 0


def test_migration_reaches_branch_tables_and_merged_file_entries(
    db_session, project: Project, storage
) -> None:
    encrypted, scoped = storage
    branch = ProjectBranch(tenant_id=project.tenant_id, project_id=project.id, name="Legacy branch")
    db_session.add(branch)
    db_session.flush()
    with project_branch_scope(branch.id):
        branch_table = _table(project, project_branch_id=branch.id)
        db_session.add(branch_table)
        db_session.flush()
        branch_key = f"datatables/{project.id}/{branch_table.id}/transactions/branch.parquet"
        merged_key = f"datatables/{project.id}/{branch_table.id}/transactions/merged.parquet"
        db_session.add(_transaction(branch_table, branch_key))
        db_session.add(_transaction(branch_table, merged_key))
        db_session.flush()
    main_table = _table(project)
    db_session.add(main_table)
    db_session.flush()
    # A merge moves the branch table's file entry onto Main's table.
    main_transaction = _transaction(main_table, merged_key)
    db_session.add(main_transaction)
    db_session.flush()
    db_session.add(
        DataTableFile(
            tenant_id=project.tenant_id,
            datatable_id=main_table.id,
            content="data",
            parquet_object_key=merged_key,
            row_count=1,
            begin_transaction_id=main_transaction.id,
        )
    )
    db_session.commit()
    encrypted.put(branch_key, b"branch bytes")
    encrypted.put(merged_key, b"merged bytes")

    objects = _manifest(db_session, [CATEGORY_DATATABLES], project_id=project.id)

    assert {item.object_key for item in objects} == {branch_key, merged_key}
    assert all(item.rejection is None for item in objects)
    applied = migrate_legacy_object_list(objects, backend=scoped, apply=True)
    assert applied["migrated"] == 2
    with tenant_scope(project.tenant_id):
        assert scoped.get(branch_key) == b"branch bytes"
        assert scoped.get(merged_key) == b"merged bytes"


@pytest.mark.parametrize("suffix", [".parquet", f"/archives/{uuid.uuid4()}.parquet"])
def test_migration_does_not_claim_missing_blob_was_recovered(
    db_session, project: Project, storage, suffix
) -> None:
    _, scoped = storage
    table = _table(project)
    table.archived_parquet_key = f"datatables/{project.id}/{table.id}{suffix}"
    db_session.add(table)
    db_session.commit()

    result = migrate_legacy_object_list(
        _manifest(db_session, [CATEGORY_DATATABLES], project_id=project.id),
        backend=scoped,
        apply=True,
    )

    assert result["missing_both"] == 1
    assert result["migrated"] == 0


def test_migration_rejects_cross_namespace_reference_without_copying(
    db_session, project: Project, storage
) -> None:
    encrypted, scoped = storage
    other_project = Project(tenant_id=project.tenant_id, name="Producer", owner_id=project.owner_id)
    db_session.add(other_project)
    db_session.flush()
    # The database admits a borrowed key only when a sister project already owns it.
    producer = _table(other_project, id=uuid.uuid4())
    foreign_key = f"datatables/{other_project.id}/{producer.id}.parquet"
    producer.archived_parquet_key = foreign_key
    db_session.add(producer)
    db_session.flush()
    table = _table(project, archived_parquet_key=foreign_key)
    db_session.add(table)
    db_session.commit()
    encrypted.put(foreign_key, b"another project's bytes")

    result = migrate_legacy_object_list(
        _manifest(db_session, [CATEGORY_DATATABLES], project_id=project.id),
        backend=scoped,
        apply=True,
    )

    assert result["rejected"] == 1
    assert result["migrated"] == 0
    assert "outside its owner's storage namespace" in result["details"][0]["error"]
    with tenant_scope(project.tenant_id):
        assert scoped.exists(foreign_key) is False


def test_migration_never_overwrites_existing_scoped_object(
    db_session, project: Project, storage
) -> None:
    encrypted, scoped = storage
    file_asset = FileAsset(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="report",
        filename="report.pdf",
        content_type="application/pdf",
        blob_key="pending",
    )
    db_session.add(file_asset)
    db_session.flush()
    file_asset.blob_key = f"files/{project.id}/{file_asset.id}.bin"
    db_session.commit()
    encrypted.put(file_asset.blob_key, b"stale legacy bytes")
    with tenant_scope(project.tenant_id):
        scoped.put(file_asset.blob_key, b"current scoped bytes")

    result = migrate_legacy_object_list(
        _manifest(db_session, [CATEGORY_FILES], project_id=project.id),
        backend=scoped,
        apply=True,
    )

    assert result["already_scoped"] == 1
    assert result["migrated"] == 0
    with tenant_scope(project.tenant_id):
        assert scoped.get(file_asset.blob_key) == b"current scoped bytes"


def test_migration_copies_current_file_blob_and_earlier_revision(
    db_session, project: Project, storage
) -> None:
    encrypted, scoped = storage
    file_asset = FileAsset(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="report",
        filename="report.pdf",
        content_type="application/pdf",
        blob_key="pending",
    )
    db_session.add(file_asset)
    db_session.flush()
    original_key = f"files/{project.id}/{file_asset.id}.bin"
    revised_key = f"files/{project.id}/{file_asset.id}.v2.bin"
    file_asset.blob_key = revised_key
    db_session.add(
        AssetVersion(
            tenant_id=project.tenant_id,
            asset_kind="file",
            asset_id=file_asset.id,
            version_number=1,
            snapshot={"blob_key": original_key, "content_type": "application/pdf"},
        )
    )
    db_session.commit()
    encrypted.put(original_key, b"revision one")
    encrypted.put(revised_key, b"revision two")

    objects = _manifest(db_session, [CATEGORY_FILES], project_id=project.id)
    applied = migrate_legacy_object_list(objects, backend=scoped, apply=True, concurrency=4)

    assert applied["categories"][CATEGORY_FILES]["migrated"] == 2
    with tenant_scope(project.tenant_id):
        assert scoped.get(original_key) == b"revision one"
        assert scoped.get(revised_key) == b"revision two"


def test_migration_copies_referenced_tenant_logo(db_session, project: Project, storage) -> None:
    encrypted, scoped = storage
    tenant = db_session.get(Tenant, project.tenant_id)
    assert tenant is not None
    tenant.settings_json = {
        **(tenant.settings_json or {}),
        BRANDING_KEY: {"logo_content_type": "image/png"},
    }
    db_session.add(tenant)
    db_session.commit()
    key = f"tenant-logos/{tenant.id}"
    encrypted.put(key, b"png bytes")

    objects = [
        item
        for item in _manifest(db_session, [CATEGORY_TENANT_LOGOS])
        if item.tenant_id == tenant.id
    ]
    assert [(item.object_key, item.content_type) for item in objects] == [(key, "image/png")]
    assert _manifest(db_session, [CATEGORY_TENANT_LOGOS], project_id=project.id) == []

    applied = migrate_legacy_object_list(objects, backend=scoped, apply=True)
    assert applied["migrated"] == 1
    with tenant_scope(tenant.id):
        assert scoped.get(key) == b"png bytes"


def test_migration_copies_thumbnail_into_tenantless_project_namespace(
    db_session, admin_user, storage
) -> None:
    encrypted, scoped = storage
    with tenant_scope(None):
        project = Project(
            id=uuid.uuid4(), tenant_id=None, name="Tenantless", owner_id=admin_user.id
        )
        db_session.add(project)
        db_session.flush()
        workspace_id = uuid.uuid4()
        # The operator-restore shape: one segment under the workspace's key.
        key = f"workspace-thumbnails/None/app/{workspace_id}/restored-{uuid.uuid4()}"
        db_session.add(
            WorkspaceThumbnail(
                tenant_id=None,
                project_id=project.id,
                workspace_kind="app",
                workspace_id=workspace_id,
                object_key=key,
                content_type="image/jpeg",
                source_updated_at=datetime.now(timezone.utc),
                captured_at=datetime.now(timezone.utc),
            )
        )
        db_session.commit()
    encrypted.put(key, b"jpeg bytes")

    objects = _manifest(db_session, [CATEGORY_WORKSPACE_THUMBNAILS], project_id=project.id)
    applied = migrate_legacy_object_list(objects, backend=scoped, apply=True)

    assert applied["migrated"] == 1
    # Read exactly as the serving route does.
    with project_storage_scope(None, project.id):
        assert scoped.get(key) == b"jpeg bytes"


def test_migration_copies_branch_keyed_avatar_and_rejects_tenant_mismatch(
    db_session, project: Project, storage
) -> None:
    encrypted, scoped = storage
    entity_id = uuid.uuid4()
    branch_key = f"asset-avatars/{project.tenant_id}/branches/{uuid.uuid4()}/entity/{entity_id}"
    db_session.add(
        AssetAvatar(
            tenant_id=project.tenant_id,
            project_id=project.id,
            asset_kind="entity",
            asset_id=entity_id,
            object_key=branch_key,
            content_type="image/webp",
            size_bytes=4,
        )
    )
    db_session.commit()
    encrypted.put(branch_key, b"webp")

    objects = _manifest(db_session, [CATEGORY_ASSET_AVATARS], project_id=project.id)
    applied = migrate_legacy_object_list(objects, backend=scoped, apply=True)
    assert applied["migrated"] == 1
    with tenant_scope(project.tenant_id):
        assert scoped.get(branch_key) == b"webp"


def test_manifest_rejects_avatar_whose_tenant_disagrees_with_project(
    db_session, project: Project
) -> None:
    other = Tenant(name="Other", slug=f"other-{uuid.uuid4().hex[:8]}", status="active")
    db_session.add(other)
    db_session.flush()
    other_tenant_id = other.id
    entity_id = uuid.uuid4()
    with tenant_scope(other_tenant_id):
        db_session.add(
            AssetAvatar(
                tenant_id=other_tenant_id,
                project_id=project.id,
                asset_kind="entity",
                asset_id=entity_id,
                object_key=f"asset-avatars/{other_tenant_id}/entity/{entity_id}",
                content_type="image/png",
                size_bytes=1,
            )
        )
        db_session.commit()

    objects = _manifest(db_session, [CATEGORY_ASSET_AVATARS], project_id=project.id)

    assert [item.rejection for item in objects] == ["row tenant does not match its owning project"]


def test_migration_requires_tenant_scoped_backend(storage) -> None:
    encrypted, _ = storage
    with pytest.raises(ObjectStorageError, match="requires object_storage_tenant_scoped"):
        migrate_legacy_object_list([], backend=encrypted, apply=True)


def test_manifest_rejects_unknown_category(db_session) -> None:
    with pytest.raises(ValueError, match="unknown legacy object category"):
        _manifest(db_session, ["network_graph_projections"])


def _chain(backend) -> list[str]:
    names = []
    while backend is not None:
        names.append(type(backend).__name__)
        backend = getattr(backend, "_inner", None)
    return names


def test_unmetered_migration_storage_keeps_scope_encryption_and_capacity(tmp_path) -> None:
    encryption_key = Fernet.generate_key().decode("ascii")
    stack = TenantScopedBackend(
        EncryptingBackend(
            MeteredStorageBackend(
                ResourceStorageQuotaBackend(LocalFilesystemBackend(tmp_path), tenant_scoped=True),
                tenant_scoped=True,
            ),
            ChunkedAesGcmCipher(encryption_key, legacy_cipher=FernetCipher(encryption_key)),
        )
    )

    migration_storage = unmetered_migration_storage(stack)

    assert _chain(migration_storage) == [
        "TenantScopedBackend",
        "EncryptingBackend",
        "ResourceStorageQuotaBackend",
        "LocalFilesystemBackend",
    ]
    # The application's cached stack is untouched.
    assert "MeteredStorageBackend" in _chain(stack)


def test_unmetered_migration_storage_refuses_unknown_composition(tmp_path) -> None:
    with pytest.raises(ObjectStorageError, match="Unrecognized object-storage accounting"):
        unmetered_migration_storage(TenantScopedBackend(LocalFilesystemBackend(tmp_path)))
    with pytest.raises(ObjectStorageError, match="requires object_storage_tenant_scoped"):
        unmetered_migration_storage(LocalFilesystemBackend(tmp_path))


def test_manifest_rejects_tenantless_avatar_that_no_reader_could_serve(
    db_session, admin_user
) -> None:
    entity_id = uuid.uuid4()
    with tenant_scope(None):
        project = Project(
            id=uuid.uuid4(), tenant_id=None, name="Tenantless", owner_id=admin_user.id
        )
        db_session.add(project)
        db_session.flush()
        db_session.add(
            AssetAvatar(
                tenant_id=None,
                project_id=project.id,
                asset_kind="entity",
                asset_id=entity_id,
                object_key=f"asset-avatars/shared/entity/{entity_id}",
                content_type="image/png",
                size_bytes=1,
            )
        )
        db_session.commit()

    objects = _manifest(db_session, [CATEGORY_ASSET_AVATARS], project_id=project.id)

    assert [item.rejection for item in objects] == ["avatar storage requires a tenant-owned avatar"]


def test_manifest_rejects_thumbnail_pointing_at_another_workspace(
    db_session, project: Project
) -> None:
    workspace_id = uuid.uuid4()
    db_session.add(
        WorkspaceThumbnail(
            tenant_id=project.tenant_id,
            project_id=project.id,
            workspace_kind="app",
            workspace_id=workspace_id,
            object_key=f"workspace-thumbnails/{project.tenant_id}/app/{uuid.uuid4()}",
            content_type="image/jpeg",
            source_updated_at=datetime.now(timezone.utc),
            captured_at=datetime.now(timezone.utc),
        )
    )
    db_session.commit()

    objects = _manifest(db_session, [CATEGORY_WORKSPACE_THUMBNAILS], project_id=project.id)

    assert [item.rejection for item in objects] == [
        "row references an object outside its owner's storage namespace"
    ]
