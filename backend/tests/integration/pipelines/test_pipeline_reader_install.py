"""Reader functions install atomically while ordinary public-table writes continue."""

import threading

import pytest
from alembic import command
from sqlalchemy import Engine, event, text

from backend.tests.support.historical_access import at_access_revision, migration_config

pytestmark = pytest.mark.integration


@at_access_revision("0745")
def test_reader_install_rolls_back_partial_ddl_and_reenters_under_writer_locks(owner_engine):
    config = migration_config(owner_engine)
    fail_once = [True]

    def before_execute(connection, cursor, statement, parameters, context, executemany):
        if "CREATE FUNCTION lodge_private.pipeline_document_units" in statement and fail_once[0]:
            fail_once[0] = False
            raise RuntimeError("simulated reader source install failure")

    event.listen(Engine, "before_cursor_execute", before_execute)
    try:
        with pytest.raises(RuntimeError, match="simulated reader source install failure"):
            command.upgrade(config, "0746")
    finally:
        event.remove(Engine, "before_cursor_execute", before_execute)
    with owner_engine.connect() as check:
        assert check.scalar(text("SELECT version_num FROM alembic_version")) == "0745"
        assert (
            check.scalar(
                text(
                    "SELECT to_regprocedure("
                    "'lodge_private.pipeline_snapshot_asset_evidence(uuid,jsonb)')"
                )
            )
            is None
        )
    errors = []

    def upgrade():
        try:
            command.upgrade(config, "0746")
        except Exception as exc:
            errors.append(exc)

    with owner_engine.connect() as writer:
        writer.begin()
        writer.execute(
            text(
                "LOCK TABLE entities,entity_relationships,data_tables,asset_edges,"
                "managed_pipeline_runs,managed_pipeline_run_nodes,projects,users,"
                "access_keys,role_definitions IN ROW EXCLUSIVE MODE"
            )
        )
        worker = threading.Thread(target=upgrade)
        worker.start()
        worker.join(10)
        assert not worker.is_alive(), "Reader installation waited on ordinary writer locks"
    worker.join(10)
    assert not errors
    with owner_engine.connect() as check:
        assert check.scalar(text("SELECT version_num FROM alembic_version")) == "0746"
        assert (
            check.scalar(
                text(
                    "SELECT to_regprocedure('lodge_pipeline_staging_snapshot(uuid,uuid,uuid,text)')"
                )
            )
            is not None
        )
