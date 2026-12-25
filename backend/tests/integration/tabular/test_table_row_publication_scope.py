"""Both row publishers reject inherited storage before any metadata or catalog write."""

import uuid

import pyarrow as pa
import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_scope import BranchScopeViolation, selected_branch_scope
from backend.core.tables.transactions.row_rewrite import publish_native_rewrite
from backend.core.tables.transactions.row_rewrite_iceberg import publish_iceberg_rewrite
from backend.models.tables.data_tables import DataTable
from backend.tests.integration.tabular.test_table_row_rule_backfill import access_fixture as access_fixture
from backend.tests.integration.tabular.test_table_row_rule_backfill import (
    iceberg_catalog as iceberg_catalog,
)
from backend.tests.integration.tabular.test_table_row_rule_backfill import native_storage as native_storage
from backend.tests.integration.tabular.test_table_row_rule_backfill import system
from backend.tests.integration.tabular.test_table_row_rule_backfill import world as world

pytestmark = pytest.mark.integration


def test_wrong_branch_publisher_refuses_before_catalog_or_metadata_changes(world, monkeypatch):
    w = world
    with system(monkeypatch), Session(w.owner_engine) as session:
        table = session.get(DataTable, w.table_id)
        before = table.live_transaction_id
        tx_count = session.scalar(
            text("SELECT count(*) FROM data_table_transactions WHERE datatable_id=:id"),
            {"id": table.id},
        )
        with selected_branch_scope(uuid.uuid4()):
            with pytest.raises(BranchScopeViolation):
                if w.storage_format == "iceberg":
                    publish_iceberg_rewrite(session, table, uuid.uuid4(), [], [], pa.schema([]))
                else:
                    publish_native_rewrite(
                        session, table, uuid.uuid4(), [], [], idempotency_key="wrong-branch"
                    )
        session.rollback()
        assert session.get(DataTable, w.table_id).live_transaction_id == before
        assert (
            session.scalar(
                text("SELECT count(*) FROM data_table_transactions WHERE datatable_id=:id"),
                {"id": table.id},
            )
            == tx_count
        )
