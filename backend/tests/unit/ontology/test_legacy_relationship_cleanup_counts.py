"""Legacy cleanup counts actual removals and preserves cancellation boundaries."""

import uuid
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from backend.core.ontology.branch_scope import project_branch_scope
from backend.modules.ontology.tabular_mapping.materialization import (
    cleanup_relationship_outputs as outputs,
)
from backend.modules.ontology.tabular_mapping.materialization import (
    stale_output_rows as rows,
)
from backend.modules.ontology.tabular_mapping.materialization.progress import StageTimings


def test_count_uses_deleted_rows_and_branch_hidden_edges(monkeypatch):
    project, tenant, branch, table = [uuid.uuid4() for _ in range(4)]
    own, concurrent, inherited, foreign = [uuid.uuid4() for _ in range(4)]
    candidates = {
        key: SimpleNamespace(
            id=key,
            project_id=project,
            tenant_id=tenant if key != foreign else uuid.uuid4(),
            project_branch_id=None if key == inherited else branch,
            properties={"_tabular": {"datatable_id": str(table)}},
        )
        for key in (own, concurrent, inherited, foreign)
    }
    monkeypatch.setattr(
        rows,
        "_relationship_contribution_batches",
        lambda *a, **k: iter([[(uuid.uuid4(), str(key), key) for key in candidates]]),
    )
    monkeypatch.setattr(rows, "visible_rows_for_kind", lambda *a, **k: candidates)
    markers = Mock()
    monkeypatch.setattr(rows, "record_visible_branch_relationship_deletions", markers)
    session = Mock(info={})
    # One physical row vanished concurrently; count DELETE RETURNING, not candidates.
    session.scalars.return_value.all.return_value = [own]
    checkpoint = Mock()
    with project_branch_scope(branch):
        count = rows.delete_legacy_stale_relationship_edges(
            session,
            datatable=SimpleNamespace(id=table),
            project_id=project,
            tenant_id=tenant,
            seen_relationship_keys=set(),
            seen_relationship_ids=set(),
            mapping_ids=[uuid.uuid4()],
            phase_checkpoint=checkpoint,
        )
    assert count == 2  # One physical row plus one inherited edge hidden on this branch.
    assert {edge.id for edge in markers.call_args.kwargs["relationships"]} == {
        own,
        concurrent,
        inherited,
    }
    assert checkpoint.call_count == 2
    assert "RETURNING entity_relationships.id" in str(session.scalars.call_args.args[0])


def test_cancel_before_legacy_lookup(monkeypatch):
    scan = Mock()
    monkeypatch.setattr(rows, "_relationship_contribution_batches", scan)
    with pytest.raises(RuntimeError, match="cancelled"):
        rows.delete_legacy_stale_relationship_edges(
            Mock(),
            datatable=SimpleNamespace(id=uuid.uuid4()),
            project_id=uuid.uuid4(),
            tenant_id=None,
            seen_relationship_keys=set(),
            seen_relationship_ids=set(),
            mapping_ids=[uuid.uuid4()],
            phase_checkpoint=Mock(side_effect=RuntimeError("cancelled")),
        )
    scan.assert_not_called()


def test_closeout_includes_legacy_deletion_count(monkeypatch):
    monkeypatch.setattr(outputs, "delete_stale_relationship_bundles", Mock(return_value=2))
    monkeypatch.setattr(
        outputs, "delete_stale_relationship_contributions", Mock(return_value=(3, 4))
    )
    monkeypatch.setattr(
        outputs, "delete_predecessor_relationship_outputs", Mock(return_value=(5, 6))
    )
    legacy = Mock(return_value=7)
    monkeypatch.setattr(outputs, "delete_legacy_stale_relationship_edges", legacy)
    timings = StageTimings()
    checkpoint = Mock()
    result = outputs.delete_stale_relationship_outputs(
        Mock(),
        mapping=SimpleNamespace(id=uuid.uuid4(), project_id=uuid.uuid4()),
        datatable=SimpleNamespace(id=uuid.uuid4()),
        tenant_id=None,
        relationship_projection_envelope=SimpleNamespace(
            project_branch_id=None, projector_id="p", write_scope="s"
        ),
        row_result=SimpleNamespace(
            scratch=None,
            seen_entity_keys=set(),
            seen_relationship_keys=set(),
            seen_relationship_ids=set(),
            seen_tabular_relationship_assertion_ids=set(),
        ),
        relationship_ledger_mode="bundled",
        predecessor_relationship_mapping_ids=[],
        stage_timings_sec=timings,
        phase_checkpoint=checkpoint,
    )
    assert result == (8, 19)
    assert timings.item_counts["delete_relationship_outputs.legacy_edges"] == 7
    assert legacy.call_args.kwargs["phase_checkpoint"] is checkpoint
