"""Runs of one transform write one at a time; a pipeline step that waits is put back, not failed.

Two pipelines sharing a transform on one schedule failed the later writer on
the output row the first had just replaced. The second now waits for the
first to commit. A wait past the lock timeout tells a person the transform is
busy and is lock contention, so the engine puts the step back.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.db.lock_contention import is_lock_contention, is_transaction_abort
from backend.core.transforms.errors import TransformExecutionError
from backend.core.transforms.write_lock import BUSY_MESSAGE, hold_transform_write
from backend.models.pipelines import ManagedPipelineRunNode
from backend.modules.managed_pipelines.runs.streaming import defer_contended_node

pytestmark = pytest.mark.integration


def _waiting_writer(owner_engine, transform_id: uuid.UUID) -> TransformExecutionError | None:
    with Session(owner_engine) as session:
        session.execute(text("SET LOCAL lock_timeout = '200ms'"))
        try:
            hold_transform_write(session, transform_id)
        except TransformExecutionError as exc:
            return exc
        finally:
            session.rollback()
    return None


def test_a_second_writer_of_the_same_transform_waits_as_lock_contention(owner_engine):
    shared, other = uuid.uuid4(), uuid.uuid4()
    with Session(owner_engine) as first:
        hold_transform_write(first, shared)

        refused = _waiting_writer(owner_engine, shared)
        assert refused is not None, "the second writer must not run alongside the first"
        assert str(refused) == BUSY_MESSAGE
        assert is_lock_contention(refused)
        assert not is_transaction_abort(refused)
        node = ManagedPipelineRunNode(
            project_id=uuid.uuid4(),
            run_id=uuid.uuid4(),
            definition_id=uuid.uuid4(),
            node_key="roster",
            node_type="transform_run",
            status="running",
            attempt_count=1,
        )
        assert defer_contended_node(node, refused)
        assert node.status == "pending"

        # A different transform is not held up.
        assert _waiting_writer(owner_engine, other) is None
        first.commit()

    # The first writer's commit releases the transform.
    assert _waiting_writer(owner_engine, shared) is None
