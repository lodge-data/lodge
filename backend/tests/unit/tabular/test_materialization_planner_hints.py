"""Bulk cold-page statements opt into a bitmap heap plan, then restore."""

from sqlalchemy import text
from sqlmodel import Session

from backend.modules.ontology.tabular_mapping.materialization.planner_hints import (
    bitmap_heap_reads,
)


def _index_scans(session: Session) -> str:
    return str(session.execute(text("SHOW enable_indexscan")).scalar())


def test_hint_is_scoped_to_the_block_and_restored(db_session: Session) -> None:
    assert _index_scans(db_session) == "on"
    with bitmap_heap_reads(db_session):
        assert _index_scans(db_session) == "off"
    assert _index_scans(db_session) == "on"


def test_hint_is_discarded_by_rollback_when_the_statement_fails(db_session: Session) -> None:
    try:
        with bitmap_heap_reads(db_session):
            raise RuntimeError("statement failed")
    except RuntimeError:
        db_session.rollback()
    assert _index_scans(db_session) == "on"
