"""Legacy schema UUIDs map by project while PostgreSQL preserves exact column keys."""

import json
import uuid

import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.models.tables.data_tables import DataTable
from backend.modules.permissions.data_access.column_key_reviews import review_table_column_keys
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.tests.support.historical_access import at_access_revision, migration_config
from backend.tests.support.legacy_markings import converted_keys, legacy_marking
from backend.tests.support.marking_operators import _as


@pytest.mark.parametrize("sealed", [False, True])
@at_access_revision("0703")
def test_schema_aliases_keep_uuid_bytes_and_exact_unicode_column_sources(
    engine,
    owner_engine,
    access_fixture,
    sealed,
):
    f = access_fixture
    with Session(owner_engine) as session:
        marking = legacy_marking(
            session,
            f,
            sealed_by_default=sealed,
            blocks_read=False,
            blocks_export=False,
            blocks_embed=False,
            blocks_agent=False,
            blocks_aggregate=False,
        )
        schema = [
            {"name": name, "type": "TEXT", "access_markings": [str(marking.id)]}
            for name in ("Straße", "İ", "i")
        ]
        schema += [{"name": "STRASSE", "type": "TEXT"}]
        table = DataTable(
            tenant_id=f.tenant,
            project_id=f.project,
            display_name="Saved marked columns",
            pg_table_name=f"marking_{uuid.uuid4().hex}",
            columns=schema,
        )
        session.add(table)
        session.flush()
        table_id, marking_id = table.id, marking.id
        session.commit()
    command.upgrade(migration_config(owner_engine), "0704")
    with Session(owner_engine) as session:
        key = converted_keys(session, f, marking_id)["column_key"]
        assert session.get(DataTable, table_id).columns == schema
        fields = session.execute(
            text(
                "SELECT property_name,original_property_names FROM "
                "access_requirement_contributions WHERE project_id=:p AND "
                "target_id=:id AND property_name IS NOT NULL ORDER BY "
                "property_name,source_id"
            ),
            {"p": f.project, "id": table_id},
        ).all()
        assert fields
        assert all(name in ("straße", "i") for name, _ in fields)
        assert {original for _, originals in fields for original in originals} == {
            "Straße",
            "İ",
            "i",
        }
        review = review_table_column_keys(session, f.project, table_id)
        assert review["status"] == "verified", review
        assert session.scalar(
            text("SELECT lodge_private.canonical_marking_ids(:p,ARRAY[CAST(:mark AS uuid)])"),
            {"p": f.project, "mark": marking_id},
        ) == [key]
        session.commit()
    unknown = uuid.uuid4()
    with _as(engine, f) as session:
        assert session.scalar(
            text("SELECT lodge_table_marking_keys(:p,:id,ARRAY[CAST(:mark AS uuid)])"),
            {"p": f.project, "id": table_id, "mark": marking_id},
        ) == [key]
        rows = session.execute(
            text(
                "SELECT requested_id,key_id FROM lodge_table_marking_key_map(CAST(:batch AS jsonb))"
            ),
            {
                "batch": json.dumps(
                    [
                        {
                            "project_id": str(f.project),
                            "table_id": str(table_id),
                            "markings": [str(marking_id), str(unknown), "malformed"],
                        }
                    ]
                )
            },
        ).all()
        assert dict(rows) == {str(marking_id): key, str(unknown): None, "malformed": None}
        with pytest.raises(DBAPIError, match="same-project"):
            session.execute(
                text("SELECT lodge_table_marking_keys(:p,:id,ARRAY[CAST(:mark AS uuid)])"),
                {"p": f.project, "id": table_id, "mark": unknown},
            )
    with Session(owner_engine) as session:
        session.execute(text("SELECT lodge_private.assert_legacy_marking_sources_ready()"))
        session.execute(
            text(
                "UPDATE data_tables SET "
                "columns=jsonb_set(columns::jsonb,'{0,description}','\"Chang"
                "ed original metadata\"'::jsonb) WHERE id=:id"
            ),
            {"id": table_id},
        )
        with pytest.raises(DBAPIError, match="column marking sources changed"):
            with session.begin_nested():
                session.execute(text("SELECT lodge_private.assert_legacy_marking_sources_ready()"))
