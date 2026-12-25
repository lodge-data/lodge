"""Actual project deletion retains surviving evidence for newly allocated copies."""

import uuid
from contextlib import contextmanager
from datetime import timedelta

import pytest
from pyiceberg.io import load_file_io
from sqlalchemy import text
from sqlmodel import Session

from backend.config import settings
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.tables.iceberg.catalog_pointers import catalog_pointer
from backend.core.tables.iceberg.identity import table_identifier
from backend.core.tables.transactions.copy_table import copy_selected_table
from backend.models.assets.edges import AssetEdge
from backend.models.base import utcnow
from backend.models.documents.documents import Document
from backend.models.operations.project_deletions import ProjectDeletion
from backend.models.projects.projects import Project
from backend.tests.integration.tabular.test_table_destination_rows import (
    access_fixture as access_fixture,
)
from backend.tests.integration.tabular.test_table_destination_rows import (
    copied_world as copied_world,
)
from backend.tests.integration.tabular.test_table_destination_rows import (
    field_schema as field_schema,
)
from backend.tests.integration.tabular.test_table_destination_rows import (
    iceberg_catalog as iceberg_catalog,
)
from backend.tests.integration.tabular.test_table_destination_rows import (
    native_storage as native_storage,
)
from backend.tests.integration.tabular.test_table_destination_rows import world as world
from backend.tests.integration.tabular.test_table_row_rule_backfill import system
from backend.workers.operations import project_deletions as worker

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("retain_lineage", [False, True])
def test_real_project_worker_keeps_only_surviving_copy_references(
    copied_world, monkeypatch, iceberg_catalog, retain_lineage
):
    w = copied_world
    monkeypatch.setattr(settings, "iceberg_enabled", True)
    monkeypatch.setattr(settings, "new_table_storage_format", "iceberg")
    with w.as_viewer() as viewer:
        copied, _ = copy_selected_table(
            viewer.session, viewer.table, w.user, display_name="Managed copy"
        )
        copied_id = copied.id
        viewer.session.commit()
    with Session(w.owner_engine) as session:
        # The row-signer fixture's unused destination has no physical relation.
        # Only product-created tables participate in this deletion scenario.
        from backend.models.tables.data_tables import DataTable

        session.delete(session.get(DataTable, w.destination_id))
        session.commit()
    token = uuid.uuid4()
    other_id = None
    with Session(w.owner_engine) as session:
        keys = session.scalars(
            text(
                "SELECT object_key FROM lodge_private.table_storage_objects "
                "WHERE producer_table_id=:id AND storage_kind='iceberg_file'"
            ),
            {"id": copied_id},
        ).all()
        assert keys
        if retain_lineage:
            other = Project(
                name="Surviving evidence", owner_id=uuid.UUID(w.user.user_id), tenant_id=w.f.tenant
            )
            session.add(other)
            session.flush()
            other_id = other.id
            document = Document(
                project_id=other.id,
                tenant_id=w.f.tenant,
                title="Citation",
                source_path="review://copy",
            )
            session.add(document)
            session.flush()
            session.add(
                AssetEdge(
                    tenant_id=w.f.tenant,
                    upstream_kind="datatable",
                    upstream_id=copied_id,
                    downstream_kind="document",
                    downstream_id=document.id,
                    edge_type="derived_from",
                )
            )
        job = ProjectDeletion(
            target_project_id=w.f.project,
            project_name="Copied project",
            tenant_id=w.f.tenant,
            requested_by=uuid.UUID(w.user.user_id),
            principal=w.user.model_dump(mode="json"),
            status="running",
            lease_token=token,
            lease_expires_at=utcnow() + timedelta(minutes=5),
            deadline_at=utcnow() + timedelta(hours=1),
            attempt_count=1,
        )
        session.add(job)
        session.commit()
        job_id = job.id

    @contextmanager
    def sessions():
        with Session(w.owner_engine) as session:
            yield session

    monkeypatch.setattr(worker.runtime, "get_session", sessions)
    try:
        with system(monkeypatch), tenant_scope(w.f.tenant):
            worker._run(job_id, token)
        with Session(w.owner_engine) as session:
            job = session.get(ProjectDeletion, job_id)
            assert job.status == "succeeded"
            assert session.get(Project, w.f.project) is None
            retained = job.storage_manifest.get("retained_table_objects", [])
            assert any(obj["key"] in keys for obj in retained) is retain_lineage
        for key in keys:
            assert (
                load_file_io(properties=iceberg_catalog.properties, location=key)
                .new_input(key)
                .exists()
                is retain_lineage
            )
        assert (
            catalog_pointer(
                *table_identifier(w.f.project, copied_id, tenant_id=w.f.tenant)
            ).location
            is not None
        ) is retain_lineage
    finally:
        with Session(w.owner_engine) as session:
            session.execute(
                text("DELETE FROM domain_events WHERE payload->>'deletion_id'=:id"),
                {"id": str(job_id)},
            )
            if other_id:
                session.execute(text("DELETE FROM projects WHERE id=:id"), {"id": other_id})
            session.commit()
