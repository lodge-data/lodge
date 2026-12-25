"""Cursor lifecycle tests for streamed hard-identifier candidates."""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from backend.models.knowledge.identity_resolution import RESOLUTION_CANDIDATE_CANNOT_LINK
from backend.modules.ontology.identity_resolution.hard_ids.single_hard_id import (
    single_hard_identifier_candidates_from_db,
)
from backend.modules.ontology.identity_resolution.types import pair_key


class _StreamingRows:
    def __init__(self, rows: list[SimpleNamespace]) -> None:
        self._rows = rows
        self.closed = False

    def __iter__(self):
        return iter(self._rows)

    def all(self):
        raise AssertionError("hard-identifier candidates must not be materialized")

    def close(self) -> None:
        self.closed = True


class _StreamingSession:
    def __init__(self, rows: _StreamingRows) -> None:
        self.rows = rows
        self.statement = None

    def execute(self, statement, _params):
        self.statement = statement
        return self.rows


def _claimed_stream_fixture(row_count: int):
    keeper_id = uuid.uuid4()
    duplicate_id = uuid.uuid4()
    key = pair_key(keeper_id, duplicate_id)
    row = SimpleNamespace(
        namespace_name="doi",
        normalized_value="10.7300/claimed",
        source_entity_id=keeper_id,
        candidate_entity_id=duplicate_id,
        block_size=2,
    )
    rows = _StreamingRows([row] * row_count)
    session = _StreamingSession(rows)
    run = SimpleNamespace(
        id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
    )
    contract = SimpleNamespace(entity_type_name="publication")
    return session, rows, run, contract, {key: RESOLUTION_CANDIDATE_CANNOT_LINK}


def test_single_hard_identifier_rows_stream_without_materializing() -> None:
    session, rows, run, contract, pair_actions = _claimed_stream_fixture(2)

    result = single_hard_identifier_candidates_from_db(
        session,  # type: ignore[arg-type]
        run=run,
        contract=contract,
        namespace="doi",
        pair_actions=pair_actions,
        persist_candidates=False,
    )

    assert result.candidates == []
    assert result.stats["candidate_pairs"] == 0
    assert rows.closed is True
    assert session.statement.get_execution_options() == {
        "stream_results": True,
        "yield_per": 1_000,
    }


def test_single_hard_identifier_stream_closes_when_checkpoint_cancels() -> None:
    session, rows, run, contract, pair_actions = _claimed_stream_fixture(1_000)
    progress = Mock()
    progress.checkpoint.side_effect = RuntimeError("cancelled")

    with pytest.raises(RuntimeError, match="cancelled"):
        single_hard_identifier_candidates_from_db(
            session,  # type: ignore[arg-type]
            run=run,
            contract=contract,
            namespace="doi",
            pair_actions=pair_actions,
            persist_candidates=False,
            progress=progress,
        )

    progress.checkpoint.assert_called_once_with()
    assert rows.closed is True
