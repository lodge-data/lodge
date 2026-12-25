"""The actual project cascade claims only final, exactly owned unreferenced objects."""

import uuid
from contextlib import contextmanager
from datetime import timedelta

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.auth.base import AuthUser
from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.tables.storage.archive import archive_to_parquet
from backend.models.assets.edges import AssetEdge
from backend.models.assets.versions import AssetVersion
from backend.models.base import utcnow
from backend.models.documents.documents import Document
from backend.models.file_asset import FileAsset
from backend.models.operations.project_deletions import ProjectDeletion
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.object_storage.factory import get_object_storage
from backend.modules.object_storage.tenant_scoped import project_storage_scope
from backend.tests.integration.tabular.test_table_row_rule_backfill import (
    access_fixture as access_fixture,
)
from backend.tests.integration.tabular.test_table_row_rule_backfill import (
    iceberg_catalog as iceberg_catalog,
)
from backend.tests.integration.tabular.test_table_row_rule_backfill import (
    native_storage as native_storage,
)
from backend.tests.integration.tabular.test_table_row_rule_backfill import (
    system,
)
from backend.tests.integration.tabular.test_table_row_rule_backfill import (
    world as world,
)
from backend.tests.support.table_storage_cleanup import drain_table_cleanup
from backend.workers.operations import project_deletions as worker

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("reference", ["none", "lineage", "file", "history", "revision"])
def test_real_project_removal_manifest_keeps_surviving_other_project_lineage(
    world, monkeypatch, reference
):
    w = world
    user = AuthUser(
        user_id=w.f.principal.principal_id,
        tenant_id=w.f.tenant,
        email="remove@example.test",
        display_name="Project owner",
    )
    token = uuid.uuid4()
    other_id = None
    version_id = None
    with system(monkeypatch), Session(w.owner_engine) as session:
        archive = archive_to_parquet(session, w.table_id)
        session.commit()
        archive_to_parquet(session, w.table_id)
        if reference != "none":
            other = Project(
                name="Retained consumer", owner_id=uuid.UUID(user.user_id), tenant_id=w.f.tenant
            )
            session.add(other)
            session.flush()
            other_id = other.id
            document = Document(
                project_id=other.id,
                tenant_id=w.f.tenant,
                title="Source citation",
                source_path="review://retained-source",
            )
            session.add(document)
            session.flush()
            if reference == "lineage":
                session.add(
                    AssetEdge(
                        tenant_id=w.f.tenant,
                        upstream_kind="datatable",
                        upstream_id=w.table_id,
                        downstream_kind="document",
                        downstream_id=document.id,
                        edge_type="derived_from",
                    )
                )
            elif reference == "file":
                session.add(
                    FileAsset(
                        project_id=other.id,
                        tenant_id=w.f.tenant,
                        name="Retained evidence",
                        filename="evidence.parquet",
                        blob_key=archive.key,
                    )
                )
            else:
                snapshot = (
                    {
                        "source_transaction_id": str(
                            session.get(DataTable, w.table_id).live_transaction_id
                        )
                    }
                    if reference == "revision"
                    else {"archived_parquet_key": archive.key}
                )
                version = AssetVersion(
                    tenant_id=w.f.tenant,
                    asset_kind="document",
                    asset_id=document.id,
                    snapshot=snapshot,
                )
                session.add(version)
        job = ProjectDeletion(
            target_project_id=w.f.project,
            project_name="Removed source",
            tenant_id=w.f.tenant,
            requested_by=uuid.UUID(user.user_id),
            principal=user.model_dump(mode="json"),
            status="running",
            lease_token=token,
            lease_expires_at=utcnow() + timedelta(minutes=5),
            deadline_at=utcnow() + timedelta(hours=1),
            attempt_count=1,
        )
        session.add(job)
        session.commit()
        job_id = job.id
        if reference in {"history", "revision"}:
            version_id = version.id

    @contextmanager
    def sessions():
        with Session(w.engine) as session:
            yield session

    monkeypatch.setattr(worker.runtime, "get_session", sessions)
    with tenant_scope(w.f.tenant), principal_scope(w.f.principal):
        worker._remove_records(job_id, token, user, w.f.project)
        with Session(w.engine) as session:
            assert session.get(Project, w.f.project) is None
            job = session.get(ProjectDeletion, job_id)
            assert job.records_deleted
            manifest = job.storage_manifest
        managed = manifest["table_objects"] + manifest["tables"]
        retained = manifest["retained_table_objects"]
        if reference == "revision":
            assert retained
        elif reference != "none":
            assert any(obj["key"] == archive.key for obj in retained)
        else:
            assert managed and not retained
        worker._run(job_id, token)
        with project_storage_scope(w.f.tenant, w.f.project):
            assert get_object_storage().exists(archive.key) is (
                reference not in {"none", "revision"}
            )
        # Deleted source/context cannot become a content reader through retention.
        with Session(w.engine) as session:
            assert (
                session.scalar(
                    text("SELECT count(*) FROM data_tables WHERE id=:id"), {"id": w.table_id}
                )
                == 0
            )
    with Session(w.owner_engine) as session:
        completed = session.get(ProjectDeletion, job_id)
        assert completed.status == "succeeded"
        if retained:
            assert "retained" in completed.phase
        for obj in managed:
            assert (
                session.scalar(
                    text(
                        "SELECT state FROM lodge_private.table_storage_objects "
                        "WHERE project_id=:p AND object_key=:key"
                    ),
                    {"p": w.f.project, "key": obj["key"]},
                )
                == "deleted"
            )
        assert (
            session.scalar(
                text("SELECT count(*) FROM asset_versions WHERE project_id=:p"), {"p": w.f.project}
            )
            == 0
        )
        if reference in {"history", "revision"}:
            assert session.get(AssetVersion, version_id) is not None
            assert (
                session.scalar(
                    text(
                        "SELECT count(*) FROM lodge_private.table_storage_references "
                        "WHERE source_relation='asset_versions' AND source_id=:v AND project_id=:p"
                    ),
                    {"v": version_id, "p": w.f.project},
                )
                > 0
            )
        session.execute(
            text("DELETE FROM domain_events WHERE payload->>'deletion_id'=:j"), {"j": str(job_id)}
        )
        session.commit()
    if other_id:
        # Explicit removal of the surviving evidence is separate from project
        # deletion. Its own project receives the eventual cleanup job.
        with tenant_scope(w.f.tenant), principal_scope(w.f.principal):
            with Session(w.owner_engine) as session:
                session.execute(
                    text("DELETE FROM asset_edges WHERE upstream_id=:t"), {"t": w.table_id}
                )
                session.execute(
                    text("DELETE FROM asset_versions WHERE project_id=:p"), {"p": other_id}
                )
                session.execute(text("DELETE FROM files WHERE project_id=:p"), {"p": other_id})
                session.commit()
        result = drain_table_cleanup(w.owner_engine, other_id, w.table_id, monkeypatch)
        assert result["deleted"] == len(retained)
        with project_storage_scope(w.f.tenant, w.f.project):
            assert not get_object_storage().exists(archive.key)
        with Session(w.owner_engine) as session:
            session.execute(text("DELETE FROM projects WHERE id=:p"), {"p": other_id})
            session.commit()
