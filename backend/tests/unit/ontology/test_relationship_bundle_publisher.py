"""Bounded chunking for published relationship bundles."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from unittest.mock import Mock

import pytest

from backend.modules.ontology.tabular_mapping.materialization import (
    relationship_bundle_publisher as publisher,
)
from backend.modules.ontology.tabular_mapping.materialization.relationship_bundle_publisher import (
    iter_relationship_bundle_chunks,
)


def _row(
    *,
    row_key: str,
    bundle_id: uuid.UUID,
    relationship_id: uuid.UUID,
    target_entity_id: uuid.UUID,
    evidence_id: uuid.UUID,
    mapping_ordinal: int,
) -> dict[str, object]:
    return {
        "branch_scope_id": uuid.UUID(int=0),
        "bundle_id": bundle_id,
        "created_at": datetime(2026, 1, 1, tzinfo=UTC),
        "updated_at": datetime(2026, 1, 1, tzinfo=UTC),
        "tenant_id": None,
        "project_id": uuid.UUID(int=1),
        "project_branch_id": None,
        "mapping_id": uuid.UUID(int=2),
        "projection_run_id": uuid.UUID(int=3),
        "relationship_projection_run_id": uuid.UUID(int=4),
        "source_entity_id": uuid.UUID(int=5),
        "row_key": row_key,
        "relationship_id": relationship_id,
        "target_entity_id": target_entity_id,
        "evidence_id": evidence_id,
        "mapping_ordinal": mapping_ordinal,
        "valid_from": None,
        "valid_to": None,
    }


def test_high_fanout_chunks_keep_all_parallel_values_and_deterministic_ids() -> None:
    base_bundle_id = uuid.uuid4()
    rows = [
        _row(
            row_key="row-1",
            bundle_id=base_bundle_id,
            relationship_id=(
                uuid.uuid5(uuid.NAMESPACE_URL, "relationship-0")
                if i == 5_000
                else uuid.uuid5(uuid.NAMESPACE_URL, f"relationship-{i}")
            ),
            target_entity_id=uuid.uuid5(uuid.NAMESPACE_URL, f"target-{i}"),
            evidence_id=uuid.uuid5(uuid.NAMESPACE_URL, f"evidence-{i}"),
            mapping_ordinal=i % 2,
        )
        for i in range(10_001)
    ]

    chunks = list(iter_relationship_bundle_chunks(rows))

    assert [len(chunk["relationship_ids"]) for chunk in chunks] == [5_000, 5_000, 1]
    assert [chunk["chunk_ordinal"] for chunk in chunks] == [0, 1, 2]
    assert chunks[0]["bundle_id"] == base_bundle_id
    assert chunks[1]["bundle_id"] == uuid.uuid5(base_bundle_id, "1")
    assert chunks[2]["bundle_id"] == uuid.uuid5(base_bundle_id, "2")
    assert chunks[0]["relationship_ids"][0] == chunks[1]["relationship_ids"][0]
    assert chunks[0]["evidence_ids"][0] != chunks[1]["evidence_ids"][0]
    assert all(
        len(chunk["relationship_ids"])
        == len(chunk["target_entity_ids"])
        == len(chunk["evidence_ids"])
        == len(chunk["mapping_ordinals"])
        == len(chunk["valid_from_values"])
        == len(chunk["valid_to_values"])
        for chunk in chunks
    )
    assert sum(len(chunk["relationship_ids"]) for chunk in chunks) == len(rows)


def test_multiple_rows_and_distinct_evidence_stay_in_their_logical_chunks() -> None:
    first_bundle_id = uuid.uuid4()
    second_bundle_id = uuid.uuid4()
    relationship_id = uuid.uuid4()
    rows = [
        _row(
            row_key="row-1",
            bundle_id=first_bundle_id,
            relationship_id=relationship_id,
            target_entity_id=uuid.uuid4(),
            evidence_id=uuid.uuid4(),
            mapping_ordinal=0,
        ),
        _row(
            row_key="row-1",
            bundle_id=first_bundle_id,
            relationship_id=relationship_id,
            target_entity_id=uuid.uuid4(),
            evidence_id=uuid.uuid4(),
            mapping_ordinal=1,
        ),
        _row(
            row_key="row-2",
            bundle_id=second_bundle_id,
            relationship_id=uuid.uuid4(),
            target_entity_id=uuid.uuid4(),
            evidence_id=uuid.uuid4(),
            mapping_ordinal=0,
        ),
    ]

    chunks = list(iter_relationship_bundle_chunks(rows))

    assert len(chunks) == 2
    assert chunks[0]["row_key"] == "row-1"
    assert chunks[0]["relationship_ids"] == [relationship_id, relationship_id]
    assert chunks[0]["evidence_ids"] == [rows[0]["evidence_id"], rows[1]["evidence_id"]]
    assert chunks[0]["mapping_ordinals"] == [0, 1]
    assert chunks[1]["row_key"] == "row-2"
    assert chunks[1]["chunk_ordinal"] == 0


@pytest.mark.parametrize("close_fails", [False, True])
@pytest.mark.parametrize("failure_point", ["read", "write", "mapping"])
def test_publication_closes_cursor_on_failure(
    monkeypatch, failure_point: str, close_fails: bool
) -> None:
    failure = RuntimeError("publication failed")
    row = _row(
        row_key="row-1",
        bundle_id=uuid.uuid4(),
        relationship_id=uuid.uuid4(),
        target_entity_id=uuid.uuid4(),
        evidence_id=uuid.uuid4(),
        mapping_ordinal=0,
    )

    def observations():
        if failure_point == "read":
            raise failure
        yield row

    cursor = Mock()
    cursor.mappings.return_value = observations()
    if failure_point == "mapping":
        cursor.mappings.side_effect = failure
    if close_fails:
        cursor.close.side_effect = RuntimeError("secret connection details")
    session = Mock()
    session.execute.return_value = cursor
    monkeypatch.setattr(publisher, "lock_relationship_bundle_mappings", Mock())
    monkeypatch.setattr(publisher, "_publish_manifest", Mock(return_value=10_001))
    monkeypatch.setattr(publisher, "_upsert_chunk_batch", Mock(side_effect=failure))
    with pytest.raises(RuntimeError) as caught:
        publisher.finalize_relationship_bundle_observations(
            session,
            run_id=uuid.uuid4(),
            generation=uuid.uuid4(),
            tenant_id=None,
            project_id=uuid.uuid4(),
            project_branch_id=None,
            mapping_id=uuid.uuid4(),
        )
    assert caught.value is failure
    if close_fails:
        assert failure.__notes__ == [
            "relationship publication cursor cleanup also failed: RuntimeError"
        ]
    cursor.close.assert_called_once_with()
    assert session.execute.call_count == 1
    session.commit.assert_not_called()


def test_publication_cancellation_stops_after_bounded_write(monkeypatch) -> None:
    row = _row(
        row_key="row-1",
        bundle_id=uuid.uuid4(),
        relationship_id=uuid.uuid4(),
        target_entity_id=uuid.uuid4(),
        evidence_id=uuid.uuid4(),
        mapping_ordinal=0,
    )
    cursor = Mock()
    cursor.mappings.return_value = iter([row] * 10_001)
    session = Mock()
    session.execute.return_value = cursor
    monkeypatch.setattr(publisher, "lock_relationship_bundle_mappings", Mock())
    monkeypatch.setattr(publisher, "_publish_manifest", Mock(return_value=10_001))
    write = Mock(return_value=1)
    monkeypatch.setattr(publisher, "_upsert_chunk_batch", write)
    cancellation = RuntimeError("operator cancelled")
    observed = []

    def progress(stage, processed, total):
        observed.append((stage, processed, total))
        if processed:
            raise cancellation

    with pytest.raises(RuntimeError) as caught:
        publisher.finalize_relationship_bundle_observations(
            session,
            run_id=uuid.uuid4(),
            generation=uuid.uuid4(),
            tenant_id=None,
            project_id=uuid.uuid4(),
            project_branch_id=None,
            mapping_id=uuid.uuid4(),
            progress_callback=progress,
        )
    assert caught.value is cancellation
    write.assert_called_once()
    assert len(write.call_args.args[1][0]["relationship_ids"]) == 5_000
    assert observed[-1] == ("projecting_relationships", 5_000, 10_001)
    cursor.close.assert_called_once_with()
    assert session.execute.call_count == 1
    session.commit.assert_not_called()


def test_direct_bundle_writer_rejects_unsupported_storage_before_writing():
    from backend.modules.ontology.tabular_mapping.materialization.relationship_bundles import (
        persist_relationship_bundle_values,
    )

    session = Mock()
    session.get_bind.return_value.dialect.name = "sqlite"
    with pytest.raises(RuntimeError, match="requires PostgreSQL"):
        persist_relationship_bundle_values(session, [{"row_key": "source"}])
    session.merge.assert_not_called()
    session.execute.assert_not_called()
