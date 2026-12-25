import uuid
from types import SimpleNamespace

import pytest
from sqlmodel import Session

import backend.modules.ontology.identity_resolution as ir
import backend.modules.ontology.identity_resolution.runs.run_maintenance as identity_resolution_run_maintenance  # noqa: E501
import backend.modules.ontology.identity_resolution.runs.runs as identity_resolution_runs
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import EntityResolutionContract
from backend.models.projects.projects import Project
from backend.tests.support.recorded_sql import analyze_call, recorded_statement


def test_resolution_run_records_stage_timings_for_disabled_contract(
    db_session: Session,
    project: Project,
) -> None:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="derived_trial_evidence_record",
        canonical_name="Evidence record",
        aliases=[],
        properties={},
        mention_count=1,
    )
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="derived_trial_evidence_record",
        version=1,
        enabled=True,
        strategy="disabled",
        hard_identifier_namespaces=[],
        weak_identifier_namespaces=[],
    )
    db_session.add_all([entity, contract])
    db_session.commit()

    result = ir.run_contract_resolution(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
    )

    assert result.graph_revision is None
    _assert_stage_timings(
        result.run.metadata_json["resolution_stage_timings_sec"],
        expected_stages={
            "active_entity_count",
            "activation_audit_metrics",
            "candidate_build",
            "activation_gate",
            "decision_write",
            "candidate_compaction",
            "total",
        },
    )


def test_committed_resolution_run_records_post_commit_table_maintenance(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="derived_trial_evidence_record",
        canonical_name="Evidence record",
        aliases=[],
        properties={},
        mention_count=1,
    )
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="derived_trial_evidence_record",
        version=1,
        enabled=True,
        strategy="disabled",
        hard_identifier_namespaces=[],
        weak_identifier_namespaces=[],
    )
    db_session.add_all([entity, contract])
    db_session.commit()
    maintained = []
    monkeypatch.setattr(
        identity_resolution_run_maintenance,
        "maintain_committed_identity_resolution_run_tables",
        lambda _session: maintained.append(True),
    )

    result = ir.run_committed_contract_resolution(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
    )

    assert maintained == [True]
    assert result.run.metadata_json["post_commit_resolution_table_maintenance_sec"] >= 0


def test_committed_resolution_maintenance_includes_revision_memberships() -> None:
    assert (
        "entity_graph_revision_memberships"
        in identity_resolution_run_maintenance.IDENTITY_RESOLUTION_RUN_MAINTENANCE_TABLES
    )


def test_resolution_run_records_stage_timings_for_probabilistic_contract(
    db_session: Session,
    project: Project,
    install_fake_adjudicator,
) -> None:
    install_fake_adjudicator()
    entities = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="organization",
            canonical_name="Novo Nordisk",
            aliases=[],
            properties={},
            mention_count=1,
        )
        for _ in range(3)
    ]
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="organization",
        version=1,
        enabled=True,
        strategy="qa_sample",
        hard_identifier_namespaces=[],
        weak_identifier_namespaces=[],
        splink_blocking_config={
            "allow_sql_only_blocking": True,
            "max_block_size": 10,
            "max_candidate_pairs": 100,
        },
        qa_sample_size=1,
        activation_gate_config={
            "enabled": True,
            "source_definition_required": False,
            "fail_on_candidate_truncation": True,
        },
    )
    db_session.add_all([*entities, contract])
    db_session.commit()

    result = ir.run_contract_resolution(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
    )

    _assert_stage_timings(
        result.run.metadata_json["resolution_stage_timings_sec"],
        expected_stages={
            "identifier_claim_backfill",
            "identity_statistics_refresh",
            "candidate_build",
            "decision_write",
            "decision_write.analyze_candidate_inputs",
            "decision_write.apply_decision_links",
            "decision_write.count_decision_links",
            "decision_write.flush",
            "decision_write.prepare_tables",
            "decision_write.select_decision_links",
            "decision_write.stage_candidate_inputs",
            "decision_write.update_candidate_links",
            "decision_write.upsert_decisions",
            "candidate_compaction",
            "total",
        },
    )


@pytest.mark.parametrize("ann_lane", [False, True])
def test_resolution_counts_embedding_progress_only_for_ann_contracts(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    install_fake_adjudicator,
    ann_lane: bool,
) -> None:
    install_fake_adjudicator()
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name="Novo Nordisk",
        aliases=[],
        properties={},
        mention_count=1,
    )
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="organization",
        version=1,
        enabled=True,
        strategy="qa_sample",
        hard_identifier_namespaces=[],
        weak_identifier_namespaces=[],
        splink_blocking_config={
            "allow_sql_only_blocking": True,
            "blocking_rules": ["canonical_name_normalized"],
            "max_block_size": 10,
            "max_candidate_pairs": 100,
        },
        qa_sample_size=1,
        activation_gate_config={
            "enabled": True,
            "source_definition_required": False,
        },
    )
    db_session.add_all([entity, contract])
    db_session.commit()

    original_count = identity_resolution_runs._active_entity_count
    count_calls = 0
    progress_stages: list[str] = []
    progress_operations: list[str] = []
    embedding_totals: list[int] = []

    def counted_active_entities(*args, **kwargs) -> int:
        nonlocal count_calls
        count_calls += 1
        return original_count(*args, **kwargs)

    class _Progress:
        def checkpoint(self) -> None:
            return None

        def stage(self, name: str) -> None:
            progress_stages.append(name)

        def operation_start(self, operation: str, **_kwargs) -> None:
            progress_operations.append(operation)

        def operation_clear(self) -> None:
            progress_operations.append("")

        def embedding_total_set(self, total: int) -> None:
            embedding_totals.append(total)

        def embedding_progress_set(self, _embedded: int) -> None:
            pytest.fail("non-ANN contracts must not report embedding work")

    monkeypatch.setattr(
        identity_resolution_runs,
        "_active_entity_count",
        counted_active_entities,
    )
    monkeypatch.setattr(
        identity_resolution_runs,
        "contract_uses_embedding_ann",
        lambda _contract: ann_lane,
    )

    ir.run_contract_resolution(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        progress=_Progress(),  # type: ignore[arg-type]
    )

    assert count_calls == (2 if ann_lane else 1)
    assert embedding_totals == ([1] if ann_lane else [])
    expected_operations = ["identity_statistics", "identifier_claim_backfill"]
    if ann_lane:
        expected_operations.append("embedding_backfill")
    expected_operations.extend(["active_entity_count", "", "activation_candidates", ""])
    assert progress_operations == expected_operations
    expected_stages = ["preflight"]
    if ann_lane:
        expected_stages.append("embedding")
    expected_stages.extend(["blocking", "blocking", "decisions", "apply", "finalize"])
    assert progress_stages == expected_stages


def test_identity_resolution_statistics_refresh_runs_once_per_project() -> None:
    session = _FakeStatisticsRefreshSession(sampled_entities=0)
    project_id = uuid.uuid4()

    identity_resolution_runs._refresh_identity_resolution_statistics(
        session,  # type: ignore[arg-type]
        project_id=project_id,
        min_project_entities=0,
    )
    identity_resolution_runs._refresh_identity_resolution_statistics(
        session,  # type: ignore[arg-type]
        project_id=project_id,
        min_project_entities=0,
    )

    assert session.statements == [
        analyze_call("entities"),
        analyze_call("entity_identifier_claims"),
        analyze_call("entity_tabular_contributions"),
    ]


def test_identity_resolution_statistics_refresh_can_skip_analyze(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LODGE_SKIP_IDENTITY_RESOLUTION_ANALYZE", "1")
    session = _FakeStatisticsRefreshSession(sampled_entities=50_000)
    project_id = uuid.uuid4()

    identity_resolution_runs._refresh_identity_resolution_statistics(
        session,  # type: ignore[arg-type]
        project_id=project_id,
        min_project_entities=0,
    )

    assert session.statements == []


def test_identity_resolution_statistics_refresh_skips_small_project() -> None:
    session = _FakeStatisticsRefreshSession(sampled_entities=3)
    project_id = uuid.uuid4()

    identity_resolution_runs._refresh_identity_resolution_statistics(
        session,  # type: ignore[arg-type]
        project_id=project_id,
    )
    identity_resolution_runs._refresh_identity_resolution_statistics(
        session,  # type: ignore[arg-type]
        project_id=project_id,
    )

    assert len(session.statements) == 1
    assert "SELECT count(*)::bigint AS sampled_entities" in session.statements[0]


def test_identity_resolution_statistics_refresh_skips_mid_sized_project() -> None:
    session = _FakeStatisticsRefreshSession(sampled_entities=10_000)
    project_id = uuid.uuid4()

    identity_resolution_runs._refresh_identity_resolution_statistics(
        session,  # type: ignore[arg-type]
        project_id=project_id,
    )

    assert len(session.statements) == 1
    assert "lodge_analyze_table" not in session.statements[0]


def test_identity_resolution_statistics_refresh_runs_for_large_project() -> None:
    session = _FakeStatisticsRefreshSession(sampled_entities=50_000)
    project_id = uuid.uuid4()

    identity_resolution_runs._refresh_identity_resolution_statistics(
        session,  # type: ignore[arg-type]
        project_id=project_id,
    )

    assert "pg_stat_user_tables" in session.statements[1]
    assert session.statements[2:] == [
        analyze_call("entities"),
        analyze_call("entity_identifier_claims"),
        analyze_call("entity_tabular_contributions"),
    ]


def test_identity_resolution_statistics_refresh_reuses_fresh_database_stats() -> None:
    session = _FakeStatisticsRefreshSession(
        sampled_entities=50_000,
        statistics_fresh=True,
    )

    identity_resolution_runs._refresh_identity_resolution_statistics(
        session,  # type: ignore[arg-type]
        project_id=uuid.uuid4(),
    )

    assert len(session.statements) == 2
    assert "pg_stat_user_tables" in session.statements[1]
    assert all("lodge_analyze_table" not in statement for statement in session.statements)


class _FakeStatisticsRefreshResult:
    def __init__(self, *, sampled_entities: int, statistics_fresh: bool) -> None:
        self._sampled_entities = sampled_entities
        self._statistics_fresh = statistics_fresh

    def one(self) -> object:
        return SimpleNamespace(sampled_entities=self._sampled_entities)

    def all(self) -> list[object]:
        if not self._statistics_fresh:
            return []
        return [
            SimpleNamespace(
                relname=table_name,
                n_live_tup=1_000_000,
                n_mod_since_analyze=0,
                analyzed_at=object(),
            )
            for table_name in (
                "entities",
                "entity_identifier_claims",
                "entity_tabular_contributions",
            )
        ]


class _FakeStatisticsRefreshSession:
    dialect = SimpleNamespace(name="postgresql")

    def __init__(self, *, sampled_entities: int, statistics_fresh: bool = False) -> None:
        self.info: dict[str, object] = {}
        self.statements: list[str] = []
        self._sampled_entities = sampled_entities
        self._statistics_fresh = statistics_fresh

    def execute(self, statement: object, params: object | None = None) -> object:
        self.statements.append(recorded_statement(statement, params))
        return _FakeStatisticsRefreshResult(
            sampled_entities=self._sampled_entities,
            statistics_fresh=self._statistics_fresh,
        )


def _assert_stage_timings(
    stage_timings: dict[str, float],
    *,
    expected_stages: set[str],
) -> None:
    assert set(stage_timings) >= expected_stages
    assert all(isinstance(value, float) and value >= 0 for value in stage_timings.values())


def test_claim_statistics_refresh_follows_only_large_cold_backfills(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A large cold backfill re-analyzes claims; small ones stay on autovacuum."""

    from unittest.mock import MagicMock

    from backend.modules.ontology.identity_resolution import statistics

    monkeypatch.delenv("LODGE_SKIP_IDENTITY_RESOLUTION_ANALYZE", raising=False)
    session = MagicMock()
    session.dialect.name = "postgresql"
    statistics.refresh_identifier_claim_statistics(
        session,
        inserted_claims=statistics.MIN_MODIFIED_ROWS_FOR_REFRESH - 1,
    )
    session.execute.assert_not_called()

    statistics.refresh_identifier_claim_statistics(
        session,
        inserted_claims=statistics.MIN_MODIFIED_ROWS_FOR_REFRESH,
    )
    assert session.execute.call_count == 1
    assert recorded_statement(*session.execute.call_args.args) == analyze_call(
        "entity_identifier_claims"
    )

    monkeypatch.setenv("LODGE_SKIP_IDENTITY_RESOLUTION_ANALYZE", "1")
    statistics.refresh_identifier_claim_statistics(session, inserted_claims=10_000)
    assert session.execute.call_count == 1
