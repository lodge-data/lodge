from __future__ import annotations

import uuid

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column

from backend.core.ontology.branch_scope import (
    is_branch_change_recorded,
    remember_branch_change,
)


class _UniqueValueBase(DeclarativeBase):
    pass


class _UniqueValue(_UniqueValueBase):
    __tablename__ = "unique_values"

    id: Mapped[int] = mapped_column(primary_key=True)
    value: Mapped[int] = mapped_column(unique=True)


def _session() -> Session:
    session = Session(create_engine("sqlite://"))
    session.execute(text("SELECT 1"))
    return session


def test_explicit_markers_are_cleared_after_each_committed_transaction() -> None:
    session = _session()
    resource_id = uuid.uuid4()
    for _ in range(100):
        session.execute(text("SELECT 1"))
        remember_branch_change(session, "relationship", resource_id)
        assert is_branch_change_recorded(session, "relationship", resource_id)
        session.commit()
        assert "branch_changes_recorded" not in session.info
        assert "branch_changes_recorded_by_transaction" not in session.info


def test_later_transaction_can_record_same_resource_again() -> None:
    session = _session()
    resource_id = uuid.uuid4()
    remember_branch_change(session, "relationship", resource_id)
    session.commit()

    session.execute(text("SELECT 1"))
    remember_branch_change(session, "relationship", resource_id)
    assert is_branch_change_recorded(session, "relationship", resource_id)
    session.rollback()
    assert "branch_changes_recorded" not in session.info


def test_nested_commit_merges_and_nested_rollback_discards_markers() -> None:
    session = _session()
    parent_id = uuid.uuid4()
    committed_child_id = uuid.uuid4()
    rolled_back_child_id = uuid.uuid4()
    remember_branch_change(session, "relationship", parent_id)

    committed = session.begin_nested()
    remember_branch_change(session, "relationship", committed_child_id)
    committed.commit()
    assert is_branch_change_recorded(session, "relationship", parent_id)
    assert is_branch_change_recorded(session, "relationship", committed_child_id)

    rolled_back = session.begin_nested()
    remember_branch_change(session, "relationship", rolled_back_child_id)
    rolled_back.rollback()
    assert is_branch_change_recorded(session, "relationship", parent_id)
    assert is_branch_change_recorded(session, "relationship", committed_child_id)
    assert not is_branch_change_recorded(session, "relationship", rolled_back_child_id)
    session.rollback()
    assert "branch_changes_recorded" not in session.info


def test_nested_child_commit_then_parent_rollback_keeps_only_outer_marker() -> None:
    session = _session()
    outer_id = uuid.uuid4()
    parent_id = uuid.uuid4()
    child_id = uuid.uuid4()
    remember_branch_change(session, "relationship", outer_id)

    parent = session.begin_nested()
    remember_branch_change(session, "relationship", parent_id)
    remember_branch_change(session, "relationship", outer_id)
    child = session.begin_nested()
    remember_branch_change(session, "relationship", child_id)
    remember_branch_change(session, "relationship", outer_id)
    child.commit()
    parent.rollback()

    assert is_branch_change_recorded(session, "relationship", outer_id)
    assert not is_branch_change_recorded(session, "relationship", parent_id)
    assert not is_branch_change_recorded(session, "relationship", child_id)
    session.rollback()


def test_failed_savepoint_commit_does_not_merge_its_marker() -> None:
    session = _session()
    _UniqueValueBase.metadata.create_all(session.get_bind())
    session.add(_UniqueValue(value=1))
    session.flush()
    parent_id = uuid.uuid4()
    failed_child_id = uuid.uuid4()
    remember_branch_change(session, "relationship", parent_id)

    child = session.begin_nested()
    remember_branch_change(session, "relationship", failed_child_id)
    remember_branch_change(session, "relationship", parent_id)
    with pytest.raises(IntegrityError):
        session.add(_UniqueValue(value=1))
        child.commit()
    child.rollback()

    assert is_branch_change_recorded(session, "relationship", parent_id)
    assert not is_branch_change_recorded(session, "relationship", failed_child_id)
    session.rollback()
