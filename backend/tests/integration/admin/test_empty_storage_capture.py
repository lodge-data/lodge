"""Reference-free inputs do not write retention tables; old references still clear."""

import json
import uuid

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.tables.storage.archive import archive_to_parquet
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

pytestmark = pytest.mark.integration


def test_empty_capture_skips_writes_but_clears_previous_references(world, monkeypatch):
    w = world
    with system(monkeypatch), Session(w.owner_engine) as session:
        archive = archive_to_parquet(session, w.table_id)
        session.commit()
        source = uuid.uuid4()
        call = text(
            "SELECT lodge_private.table_storage_capture(:p,:t,"
            "'ontology_operation_input_snapshots',:s,CAST(:payload AS jsonb))"
        )
        params = {"p": w.f.project, "t": w.f.tenant, "s": source}
        try:
            session.execute(
                text("""CREATE FUNCTION pg_temp.reject_retention_write() RETURNS trigger
                LANGUAGE plpgsql AS $$ BEGIN
                    RAISE EXCEPTION 'Unexpected retention write'; END $$""")
            )
            session.execute(
                text("""CREATE TRIGGER reject_empty_retention_delete BEFORE DELETE
                ON lodge_private.table_storage_references FOR EACH STATEMENT
                EXECUTE FUNCTION pg_temp.reject_retention_write()""")
            )
            session.execute(
                call,
                {
                    **params,
                    "payload": json.dumps(
                        {
                            "snapshot": json.dumps(
                                {"entities": [{"properties": {"reviewed_start_video_s": 10}}]}
                            )
                        }
                    ),
                },
            )
            session.execute(
                text(
                    "DROP TRIGGER reject_empty_retention_delete "
                    "ON lodge_private.table_storage_references"
                )
            )
            session.execute(
                call,
                {
                    **params,
                    "payload": json.dumps(
                        {
                            "snapshot": json.dumps(
                                {"nested": [{"archived_parquet_key": archive.key}]}
                            )
                        }
                    ),
                },
            )
            count = text(
                "SELECT count(*) FROM lodge_private.table_storage_references "
                "WHERE source_relation='ontology_operation_input_snapshots' AND source_id=:s"
            )
            assert session.scalar(count, {"s": source}) > 0
            session.execute(call, {**params, "payload": "{}"})
            assert session.scalar(count, {"s": source}) == 0
        finally:
            session.rollback()
