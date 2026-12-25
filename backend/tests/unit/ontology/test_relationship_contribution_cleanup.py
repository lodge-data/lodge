from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.ontology.branch_visibility import main_namespace_ids_sql
from backend.models.knowledge.tabular_relationship_assertions import (
    TabularRelationshipAssertion,
)
from backend.models.tables.tabular_ontology import EntityTabularContribution
from backend.modules.ontology.relationship_contributions import branch_cleanup, cleanup
from backend.modules.ontology.relationship_contributions.assertion_cleanup_page import (
    assertion_page_ctes,
)
from backend.modules.ontology.tabular_mapping.materialization.progress import StageTimings

pytestmark = pytest.mark.unit


def test_stale_cleanup_checkpoints_after_each_nonempty_page(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pages: list[int] = []

    def page(_session, **_kwargs):
        pages.append(len(pages))
        return (5_000, 0) if len(pages) == 1 else (0, 0)

    monkeypatch.setattr(cleanup, "_delete_stale_relationship_page", page)
    checkpoint = MagicMock()

    result = cleanup.delete_stale_relationship_contributions_using_active_key_table(
        MagicMock(),
        tenant_id=None,
        project_id=MagicMock(),
        projector_id="tabular:test",
        write_scope="tabular:test",
        active_key_run_id=MagicMock(),
        active_key_generation=MagicMock(),
        checkpoint=checkpoint,
    )

    assert result == (5_000, 0)
    assert pages == [0, 1]
    checkpoint.assert_called_once_with()


def test_temp_active_keys_cannot_be_checkpointed() -> None:
    with pytest.raises(ValueError, match="run-backed active keys"):
        cleanup.delete_stale_relationship_contributions_using_active_key_table(
            MagicMock(),
            tenant_id=None,
            project_id=MagicMock(),
            projector_id="tabular:test",
            write_scope="tabular:test",
            active_key_table_name="tmp_rcak_0123456789abcdef0123456789abcdef",
            checkpoint=lambda: None,
        )


def test_stale_page_probes_support_with_one_uncorrelated_candidate_array() -> None:
    captured: dict[str, str] = {}

    class _EmptyResult:
        def __iter__(self):
            return iter(())

    session = MagicMock()

    def execute(statement, _params):
        captured["sql"] = statement.text
        return _EmptyResult()

    session.execute.side_effect = execute
    mapping_id = uuid.uuid4()
    cleanup._delete_stale_relationship_page(
        session,
        tenant_id=None,
        project_id=uuid.uuid4(),
        projector_id=f"tabular_relationship_join:{mapping_id}",
        write_scope=f"tabular_relationship_join:{mapping_id}",
        active_key_run_id=uuid.uuid4(),
        active_key_generation=uuid.uuid4(),
        active_assertion_run_id=uuid.uuid4(),
        active_key_table_name=None,
    )

    sql = captured["sql"]
    candidate_ids = "relationship_id = ANY(ARRAY(SELECT relationship_id FROM candidates))"
    assert f"other_assertion.{candidate_ids}" in sql
    assert f"other_contribution.{candidate_ids}" in sql
    # A probe correlated to each candidate lets a one-row estimate rescan the tenant per candidate.
    assert "= candidate.relationship_id" not in sql
    assert "candidate.relationship_id NOT IN (SELECT relationship_id FROM supported)" in sql
    assert "active_keys.key = c.contribution_key LIMIT 1" in sql
    assert "active_assertion.key = assertion.assertion_id::text" in sql
    assert "assertion_page AS MATERIALIZED" in sql
    assert "FROM assertion_page assertion" in sql
    assert f"AND candidate.branch_scope_id = ANY({main_namespace_ids_sql()})" in sql
    assert f"other_assertion.branch_scope_id = ANY({main_namespace_ids_sql()})" in sql
    assert "AND contribution.tenant_id IS NULL" in sql
    assert "contribution.project_branch_id IS NOT DISTINCT FROM :project_branch_id" in sql
    assert "candidate.project_branch_id IS NOT DISTINCT FROM" not in sql, "implied by the scope"
    assert "FROM entity_tabular_contributions contribution" in sql
    assert "JOIN LATERAL" in sql
    assert "candidate.entity_tabular_contribution_id = contribution.id" in sql
    assert "ORDER BY candidate.assertion_id" in sql
    assert "LIMIT 5000" in sql
    assert "assertion_cursor AS MATERIALIZED" in sql
    assert "count(*) OVER () AS scanned_count" in sql
    assert "ORDER BY contribution.row_key, contribution.id, assertion.assertion_id" in sql


def test_assertion_continuation_pushes_uuid_lower_bound_into_lateral_index_probe() -> None:
    sql = assertion_page_ctes(
        assertion_namespaces=main_namespace_ids_sql(),
        tenant_id=uuid.uuid4(),
        assertions_done=False,
        has_cursor=True,
        page_size=5_000,
        delete_all_in_scope=False,
    )

    assert "candidate.assertion_id >= CASE" in sql
    assert "THEN :assertion_after ELSE '00000000-0000-0000-0000-000000000000'::uuid" in sql
    assert "OR candidate.assertion_id <> :assertion_after" in sql


def test_branch_marker_substages_record_items_and_calls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    relationship_id, source_id, target_id = (uuid.uuid4() for _ in range(3))
    session = MagicMock()
    session.execute.side_effect = [
        SimpleNamespace(all=lambda: [(relationship_id, "played_at", source_id, target_id)]),
        SimpleNamespace(all=lambda: []),
    ]
    marker_write = MagicMock()
    monkeypatch.setattr(branch_cleanup, "record_branch_changes_bulk", marker_write)
    timings = StageTimings()

    with selected_branch_scope(uuid.uuid4()):
        branch_cleanup.record_branch_relationship_deletions(
            session,
            tenant_id=None,
            project_id=uuid.uuid4(),
            relationship_ids={relationship_id},
            stage_timings=timings,
        )

    assert marker_write.call_count == 1
    assert timings.calls["delete_relationship_outputs.branch_marker_edge_lookup"] == 1
    assert timings.item_counts["delete_relationship_outputs.branch_marker_edge_lookup"] == 1
    assert timings.calls["delete_relationship_outputs.branch_marker_existing_lookup"] == 1
    assert timings.item_counts["delete_relationship_outputs.branch_marker_existing_lookup"] == 0
    assert timings.calls["delete_relationship_outputs.branch_marker_bulk_upsert"] == 1
    assert timings.item_counts["delete_relationship_outputs.branch_marker_bulk_upsert"] == 1


def test_cleanup_progress_reports_counts_without_inventing_remaining_total() -> None:
    from backend.modules.ontology.tabular_mapping.materialization.cleanup_progress import (
        CleanupPageProgress,
    )
    from backend.modules.ontology.tabular_mapping.materialization.progress import StageTimings

    timings = StageTimings()
    sink = StageTimings()
    callback = MagicMock()
    observer = CleanupPageProgress(timings, callback, sink)
    callback.assert_called_once_with("cleaning_relationship_evidence", 0, None)
    assert "delete_relationship_outputs.scan_page" not in timings.calls
    observer(5000, 0, 0)
    observer(3, 2, 1)
    callback.assert_called_with("cleaning_relationship_evidence", 5003, None)
    assert timings.item_counts["delete_relationship_outputs.scan_page"] == 5003
    assert timings.calls["delete_relationship_outputs.scan_page"] == 2
    assert timings.source_metrics["cleanup_evidence_deleted"] == 2
    assert timings.source_metrics["cleanup_relationships_deleted"] == 1
    assert sink.item_counts["stale_cleanup.delete_relationship_outputs.scan_page"] == 5003
    assert sink.calls["stale_cleanup.delete_relationship_outputs.scan_page"] == 2
    assert sink.source_metrics["cleanup_evidence_deleted"] == 2
    next_mapping = CleanupPageProgress(timings, callback, sink)
    callback.assert_called_with("cleaning_relationship_evidence", 5003, None)
    next_mapping(1, 1, 0)
    callback.assert_called_with("cleaning_relationship_evidence", 5004, None)


def test_cleanup_measurements_are_exported_by_prometheus() -> None:
    from backend.core.observability.materialization_stage_collector import _is_allowed_stage
    from backend.core.observability.materialization_stage_contract import SOURCE_MEASUREMENTS

    for name in (
        "scan_page",
        "select_page",
        "branch_markers",
        "branch_marker_edge_lookup",
        "branch_marker_existing_lookup",
        "branch_marker_bulk_upsert",
        "delete_evidence",
        "delete_edges",
    ):
        assert _is_allowed_stage(f"stale_cleanup.delete_relationship_outputs.{name}")
    assert _is_allowed_stage("cleaning_relationship_evidence")
    assert {"cleanup_evidence_deleted", "cleanup_relationships_deleted"} <= SOURCE_MEASUREMENTS


def test_predecessor_cleanup_uses_checkpointed_path_with_empty_retention(monkeypatch) -> None:
    from backend.modules.ontology.tabular_mapping.materialization import predecessor_cleanup
    from backend.modules.ontology.tabular_mapping.materialization.progress import StageTimings

    bounded = MagicMock(return_value=(3, 2))
    legacy = MagicMock(side_effect=AssertionError("unbounded predecessor cleanup"))
    monkeypatch.setattr(
        predecessor_cleanup,
        "delete_stale_relationship_contributions_using_active_key_table",
        bounded,
    )
    monkeypatch.setattr(predecessor_cleanup, "delete_stale_relationship_contributions", legacy)
    monkeypatch.setattr(
        predecessor_cleanup, "delete_stale_relationship_bundles", MagicMock(return_value=1)
    )
    checkpoint = MagicMock()
    mapping_id = uuid.uuid4()
    result = predecessor_cleanup.delete_predecessor_relationship_outputs(
        MagicMock(),
        tenant_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        envelope=MagicMock(),
        mapping_ids=[mapping_id],
        scratch=MagicMock(),
        timings=StageTimings(),
        sink=StageTimings(),
        progress=None,
        checkpoint=checkpoint,
    )
    assert result == (3, 3)
    legacy.assert_not_called()
    assert bounded.call_args.kwargs["delete_all_in_scope"] is True
    assert bounded.call_args.kwargs["checkpoint"] is checkpoint
    assert bounded.call_args.kwargs["projector_id"] == f"tabular_relationship_join:{mapping_id}"


def test_cleanup_assertion_index_matches_migration_contract() -> None:
    indexes = {index.name: index for index in TabularRelationshipAssertion.__table__.indexes}
    index = indexes["ix_tabular_rel_assertion_branch_relationship"]

    assert [column.name for column in index.columns] == [
        "branch_scope_id",
        "relationship_id",
    ]
    assert index.dialect_options["postgresql"]["include"] == (
        "assertion_id",
        "entity_tabular_contribution_id",
        "project_branch_id",
    )

    source_index = next(
        index
        for index in EntityTabularContribution.__table__.indexes
        if index.name == "ix_entity_tabular_contrib_row"
    )
    assert [column.name for column in source_index.columns] == [
        "tenant_id",
        "mapping_id",
        "row_key",
        "id",
    ]
    assert source_index.dialect_options["postgresql"]["include"] == [
        "project_id",
        "project_branch_id",
        "entity_id",
        "relationship_id",
    ]

    assertion_source_index = next(
        index
        for index in TabularRelationshipAssertion.__table__.indexes
        if index.name == "ix_tabular_rel_assertion_entity_contribution"
    )
    assert [column.name for column in assertion_source_index.columns] == [
        "entity_tabular_contribution_id",
        "assertion_id",
    ]
    assert assertion_source_index.dialect_options["postgresql"]["include"] == (
        "branch_scope_id",
        "relationship_id",
        "project_branch_id",
    )
