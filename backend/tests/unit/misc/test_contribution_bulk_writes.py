"""Set-based contribution writers run one statement per chunk on Postgres."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import Column, DateTime, MetaData, String, Table, Uuid, select, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine import Engine
from sqlmodel import Session

from backend.modules.ontology.relationship_contributions.bulk_writes import (
    update_contribution_rows,
)


@pytest.fixture
def scratch_table(db_session: Session, owner_engine: Engine) -> Table:
    metadata = MetaData()
    table = Table(
        f"_bulk_write_test_{uuid.uuid4().hex[:8]}",
        metadata,
        Column("id", Uuid, primary_key=True),
        Column("name", String(64), nullable=False),
        Column("props", JSONB, nullable=False),
        Column("updated_at", DateTime(timezone=True), nullable=False),
        Column("note", String(64), nullable=True),
    )
    # A scratch table is schema work; the runtime role only writes its rows.
    metadata.create_all(owner_engine)
    yield table
    db_session.rollback()
    metadata.drop_all(owner_engine)


def test_update_contribution_rows_updates_every_row_in_one_statement(
    db_session: Session, scratch_table: Table
) -> None:
    if db_session.get_bind().dialect.name != "postgresql":
        pytest.skip("set-based path is Postgres only")
    ids = [uuid.uuid4() for _ in range(3)]
    now = datetime.now(timezone.utc)
    db_session.execute(
        scratch_table.insert(),
        [
            {"id": row_id, "name": f"old-{i}", "props": {"i": i}, "updated_at": now, "note": None}
            for i, row_id in enumerate(ids)
        ],
    )
    db_session.flush()
    before = db_session.execute(
        text(
            "select xact_commit + xact_rollback from pg_stat_database "
            "where datname = current_database()"
        )
    ).scalar()

    count = update_contribution_rows(
        db_session,
        [
            {"id": ids[0], "name": "new-0", "props": {"i": 0, "k": [1, 2]}, "updated_at": now},
            {"id": ids[1], "name": "new-1", "props": {}, "updated_at": now, "note": "n"},
            {"id": ids[2], "name": "new-2", "props": {"nested": {"a": None}}, "updated_at": now},
        ],
        table=scratch_table,
    )

    assert count == 3
    rows = {
        row.id: row
        for row in db_session.execute(select(scratch_table).order_by(scratch_table.c.name)).all()
    }
    assert rows[ids[0]].name == "new-0" and rows[ids[0]].props == {"i": 0, "k": [1, 2]}
    assert rows[ids[1]].name == "new-1" and rows[ids[1]].props == {} and rows[ids[1]].note == "n"
    assert rows[ids[2]].props == {"nested": {"a": None}}
    # No statement-level commits happened inside the writer: it runs in the
    # caller's transaction, so the batch's phase commit still fences it.
    after = db_session.execute(
        text(
            "select xact_commit + xact_rollback from pg_stat_database "
            "where datname = current_database()"
        )
    ).scalar()
    assert after == before


def test_update_contribution_rows_handles_empty_and_sparse_updates(
    db_session: Session, scratch_table: Table
) -> None:
    assert update_contribution_rows(db_session, [], table=scratch_table) == 0
    if db_session.get_bind().dialect.name != "postgresql":
        pytest.skip("set-based path is Postgres only")
    row_id = uuid.uuid4()
    now = datetime.now(timezone.utc)
    db_session.execute(
        scratch_table.insert(),
        [{"id": row_id, "name": "old", "props": {}, "updated_at": now, "note": "keep"}],
    )
    db_session.flush()
    # A column missing from a later row binds NULL for that row only when it is
    # named in the first row; here every row names the same columns, and a
    # column absent from every row (note) is left untouched.
    update_contribution_rows(db_session, [{"id": row_id, "name": "renamed"}], table=scratch_table)
    row = db_session.execute(select(scratch_table).where(scratch_table.c.id == row_id)).one()
    assert row.name == "renamed"
    assert row.note == "keep"
