"""Rule workers cannot release unresolved column-maintenance quarantine."""

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.classification import (
    classify_batch,
    clear_pending,
    withdraw_rule,
)
from backend.modules.permissions.data_access.column_key_reviews import (
    assert_table_column_keys_ready,
    review_table_column_keys,
)
from backend.modules.permissions.data_access.governance_rules import Progress, remove_rule
from backend.modules.permissions.data_access.key_resolver import KeyResolver
from backend.modules.permissions.data_access.record_source import records_by_id
from backend.modules.permissions.data_access.work import WorkItem
from backend.tests.integration.tabular.test_governed_table_reader import access_fixture as access_fixture
from backend.tests.integration.tabular.test_governed_table_reader import iceberg_catalog as iceberg_catalog
from backend.tests.integration.tabular.test_governed_table_reader import native_storage as native_storage
from backend.tests.integration.tabular.test_governed_table_reader import world as world
from backend.tests.integration.tabular.test_table_column_key_reviews import _legacy, _prepare
from backend.tests.integration.tabular.test_table_row_rule_backfill import system

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("worker", ["classify", "clear_pending", "withdraw", "remove"])
def test_rule_cleanup_preserves_unresolved_maintenance_hold(world, monkeypatch, worker):
    w = world
    with system(monkeypatch), Session(w.owner_engine) as session:
        _prepare(session, w)
        source = uuid.uuid4()
        _legacy(session, w, source, "strasse")
        session.execute(
            text(
                "UPDATE lodge_private.operation_rule_contributions SET source_kind='lineage' "
                "WHERE project_id=:p AND source_id=:id"
            ),
            {"p": w.f.project, "id": source},
        )
        review = review_table_column_keys(session, w.f.project, w.table_id)
        assert review["status"] == "quarantined"
        identifier = review["id"]
        # Identical IDs in different source namespaces remain independent holds.
        session.execute(
            text(
                "INSERT INTO lodge_private.access_record_holds "
                "(project_id,target_kind,target_id,rule_id,instance_id,operations) "
                "VALUES(:p,'datatable',:id,:source,'00000000-0000-0000-0000-000000000000',"
                "ARRAY['read','export'])"
            ),
            {"p": w.f.project, "id": w.table_id, "source": identifier},
        )
        session.commit()
        if worker == "classify":
            records = records_by_id(
                session,
                w.f.project,
                AssetKind.DATATABLE,
                [w.table_id],
                for_update=True,
                include_archived=True,
                include_branches=True,
            )
            assert len(records) == 1
            classify_batch(
                session,
                w.f.project,
                AssetKind.DATATABLE,
                records,
                [],
                KeyResolver(session, w.f.project),
                release_pending=True,
            )
        elif worker == "clear_pending":
            clear_pending(session, w.f.project, AssetKind.DATATABLE, [w.table_id])
        elif worker == "withdraw":
            withdraw_rule(session, w.f.project, identifier)
        else:
            item = WorkItem(
                id=uuid.uuid4(),
                tenant_id=w.f.tenant,
                project_id=w.f.project,
                kind="rule_remove",
                asset_kind=None,
                target_id=None,
                principal_kind=None,
                rule_id=identifier,
                payload={"rule_kind": "classification"},
                processed=0,
                total=None,
                cursor=None,
                attempts=1,
                requested_by=None,
            )
            remove_rule(session, item, Progress(lambda _n: True, session.commit))
        assert session.execute(
            text(
                "SELECT source_kind,rule_id FROM lodge_private.access_record_holds "
                "WHERE project_id=:p AND target_id=:id ORDER BY source_kind,rule_id"
            ),
            {"p": w.f.project, "id": w.table_id},
        ).all() == [("maintenance", identifier)]
        session.commit()
        with pytest.raises(DBAPIError) as refused:
            assert_table_column_keys_ready(session)
        assert refused.value.orig.pgcode == "23514"
        session.rollback()
    with w.as_viewer() as viewer:
        assert viewer.table is None
