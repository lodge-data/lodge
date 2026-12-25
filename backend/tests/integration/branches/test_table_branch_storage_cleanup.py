"""Branch removal preserves shared table bytes and defers exclusive-object cleanup."""

import uuid

import pytest
from sqlmodel import Session

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.tables.storage.archive import archive_to_parquet
from backend.models.project_branches import ProjectBranch
from backend.models.tables.data_tables import DataTable
from backend.modules.object_storage.factory import get_object_storage
from backend.modules.object_storage.tenant_scoped import project_storage_scope
from backend.modules.project_branches.purge import purge_branch_state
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

pytestmark = pytest.mark.integration


def test_branch_purge_keeps_live_shared_archive_until_reference_safe_worker(world, monkeypatch):
    w = world
    with system(monkeypatch), Session(w.owner_engine) as session:
        archive = archive_to_parquet(session, w.table_id)
        session.commit()
        branch = ProjectBranch(project_id=w.f.project, tenant_id=w.f.tenant, name="Remove copy")
        session.add(branch)
        session.commit()
        exclusive_id = uuid.uuid4()
        exclusive_key = f"datatables/{w.f.project}/{exclusive_id}/archives/{uuid.uuid4()}.parquet"
        with project_storage_scope(w.f.tenant, w.f.project):
            storage = get_object_storage()
            storage.put(exclusive_key, storage.get(archive.key))
        with selected_branch_scope(branch.id):
            for key, table_id in ((archive.key, uuid.uuid4()), (exclusive_key, exclusive_id)):
                session.add(
                    DataTable(
                        id=table_id,
                        project_id=w.f.project,
                        tenant_id=w.f.tenant,
                        project_branch_id=branch.id,
                        display_name="Branch archive",
                        pg_table_name=f"data_{w.f.project.hex[:8]}_{uuid.uuid4().hex[:8]}",
                        storage_format="native",
                        columns=[],
                        archived_parquet_key=key,
                    )
                )
            session.commit()
        purge_branch_state(session, branch_id=branch.id)
        session.commit()
        with project_storage_scope(w.f.tenant, w.f.project):
            assert storage.exists(archive.key)
            assert storage.exists(exclusive_key)
        assert session.get(DataTable, w.table_id) is not None
    result = drain_table_cleanup(w.owner_engine, w.f.project, exclusive_id, monkeypatch)
    assert result["deleted"] == 1
    with project_storage_scope(w.f.tenant, w.f.project):
        assert storage.exists(archive.key)
        assert not storage.exists(exclusive_key)
