"""Table reads share the project access fence; access writers stay exclusive of them."""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.tables.access.destination_rows import selection_head
from backend.tests.integration.tabular.test_governed_table_reader import World
from backend.tests.integration.tabular.test_governed_table_reader import access_fixture as access_fixture
from backend.tests.integration.tabular.test_governed_table_reader import iceberg_catalog as iceberg_catalog
from backend.tests.integration.tabular.test_governed_table_reader import native_storage as native_storage
from backend.tests.integration.tabular.test_governed_table_reader import world as world

pytestmark = pytest.mark.integration

_WRITER_FENCE = text("SELECT pg_advisory_xact_lock(hashtextextended(CAST(:p AS text),1963))")


def _short_waits(session: Session) -> None:
    session.execute(text("SET LOCAL lock_timeout = '300ms'"))


def _lock_not_granted(error: pytest.ExceptionInfo[DBAPIError]) -> bool:
    return getattr(error.value.orig, "pgcode", None) == "55P03"


def test_a_reader_does_not_wait_for_another_open_reader(world: World) -> None:
    with world.as_viewer() as first, world.as_viewer() as second:
        assert selection_head(first.session, first.table, ["id"], operation="read")
        _short_waits(second.session)
        # The first reader's transaction is still open and holds its fence.
        assert selection_head(second.session, second.table, ["id"], operation="read")
        second.session.rollback()
        first.session.rollback()


def test_an_access_writer_still_waits_for_an_open_reader(world: World) -> None:
    with world.as_viewer() as reader, Session(world.owner_engine) as writer:
        assert selection_head(reader.session, reader.table, ["id"], operation="read")
        _short_waits(writer)
        with pytest.raises(DBAPIError) as error:
            writer.execute(_WRITER_FENCE, {"p": world.f.project})
        assert _lock_not_granted(error)
        writer.rollback()
        reader.session.rollback()


def test_a_reader_still_waits_for_an_open_access_writer(world: World) -> None:
    with world.as_viewer() as reader, Session(world.owner_engine) as writer:
        writer.execute(_WRITER_FENCE, {"p": world.f.project})
        _short_waits(reader.session)
        with pytest.raises(DBAPIError) as error:
            selection_head(reader.session, reader.table, ["id"], operation="read")
        assert _lock_not_granted(error)
        reader.session.rollback()
        writer.rollback()


def test_an_export_admission_stays_exclusive_of_open_readers(world: World) -> None:
    with world.as_viewer() as reader, world.as_viewer() as exporter:
        assert selection_head(reader.session, reader.table, ["id"], operation="read")
        _short_waits(exporter.session)
        with pytest.raises(DBAPIError) as error:
            selection_head(exporter.session, exporter.table, ["id"], operation="export")
        assert _lock_not_granted(error)
        exporter.session.rollback()
        reader.session.rollback()
