"""Live stage progress for queued entity-resolution runs.

Covers the reporter's write/throttle semantics, the stage sequence the runner
emits through a full pipeline execution, and the queued-run dispatch guards
(missing / already-executed rows are dropped, not re-run).
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlmodel import Session

import backend.modules.ontology.identity_resolution.runs.run_maintenance as run_maintenance
from backend.core.public_errors import INTERNAL
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_resolution_decisions import (
    RESOLUTION_DECISION_ACCEPTED,
    RESOLUTION_DECISION_PROPOSED,
    RESOLUTION_DECISION_SUPERSEDED,
    EntityResolutionDecision,
)
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_RUN_COMPLETED,
    RESOLUTION_RUN_QUEUED,
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.fixpoint import (
    FixpointResult,
    ResolutionPass,
)
from backend.modules.ontology.identity_resolution.outcomes import SAME_ENTITY
from backend.modules.ontology.identity_resolution.runs.progress import (
    RESOLUTION_PROGRESS_STAGES,
    ResolutionRunProgress,
)
from backend.modules.ontology.identity_resolution.runs.run_dispatch import (
    execute_queued_resolution_run,
)
from backend.modules.ontology.identity_resolution.runs.run_requests import (
    create_queued_resolution_run,
)
from backend.modules.ontology.identity_resolution.types import IdentityResolutionError

pytestmark = pytest.mark.unit

_ACTIVATION_GATE_CONFIG = {
    "enabled": True,
    "source_definition_required": False,
    "fail_on_candidate_truncation": True,
}


@pytest.fixture(autouse=True)
def _skip_post_commit_vacuum(monkeypatch: pytest.MonkeyPatch) -> None:
    """VACUUM cannot run meaningfully inside the test harness; skip it."""

    monkeypatch.setattr(
        run_maintenance,
        "maintain_committed_identity_resolution_run_tables",
        lambda _session: None,
    )


@pytest.fixture
def recorded_progress(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """Capture every persisted progress payload, in write order."""

    recorded: list[dict[str, Any]] = []
    original = ResolutionRunProgress._write_locked

    def _spy(self: ResolutionRunProgress, **kwargs: Any) -> None:
        recorded.append(self._payload())
        original(self, **kwargs)

    monkeypatch.setattr(ResolutionRunProgress, "_write_locked", _spy)
    return recorded


def _probabilistic_contract(project: Project) -> EntityResolutionContract:
    return EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="organization",
        version=1,
        enabled=True,
        strategy="probabilistic_auto",
        hard_identifier_namespaces=[],
        weak_identifier_namespaces=[],
        splink_blocking_config={
            "allow_sql_only_blocking": True,
            "max_block_size": 10,
            "max_candidate_pairs": 100,
        },
        candidate_storage_policy={"retain_decision_candidates": True},
        qa_sample_size=5,
        activation_gate_config=_ACTIVATION_GATE_CONFIG,
    )


def _same_name_pair(project: Project) -> list[Entity]:
    return [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="organization",
            canonical_name="Acme Corporation",
            aliases=[],
            properties={},
            mention_count=1,
        )
        for _ in range(2)
    ]


def _accepted_decision(
    project: Project,
    *,
    winner: Entity,
    retired: Entity,
    source_kind: str = "learned_sample",
) -> EntityResolutionDecision:
    hard_identifier = source_kind == "hard_identifier"
    return EntityResolutionDecision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="organization",
        pair_key=":".join(sorted((str(winner.id), str(retired.id)))),
        source_entity_id=winner.id,
        candidate_entity_id=retired.id,
        winner_entity_id=winner.id,
        retired_entity_id=retired.id,
        source_kind=source_kind,
        evidence_label="facility_registry_id" if hard_identifier else SAME_ENTITY,
        evidence_value="FRS-123" if hard_identifier else "accepted but not materialized",
        status=RESOLUTION_DECISION_ACCEPTED,
        resolved_outcome=SAME_ENTITY,
        resolution_disposition="auto_applied",
    )


def test_reporter_writes_stage_transitions_and_throttles_scored_counts(
    session_factory,
    recorded_progress: list[dict[str, Any]],
) -> None:
    reporter = ResolutionRunProgress(
        run_id=uuid.uuid4(),
        session_factory=session_factory,
        min_write_interval_sec=3600.0,
    )

    reporter.stage("preflight")
    reporter.stage("preflight")  # idempotent re-entry: no second write
    reporter.checkpoint()
    reporter.scoring_total_add(10)
    reporter.scoring_scored_add(3)  # throttled: below total, within interval
    reporter.scoring_scored_add(7)  # total reached: forced write
    reporter.stage("decisions")

    stages = [payload["stage"] for payload in recorded_progress]
    assert stages == ["preflight", "preflight", "scoring", "scoring", "decisions"]
    scoring_final = recorded_progress[3]
    assert scoring_final["detail"] == {"pairs_scored": 10, "pairs_total": 10}
    assert scoring_final["stage_index"] == RESOLUTION_PROGRESS_STAGES.index("scoring") + 1
    assert scoring_final["stage_total"] == len(RESOLUTION_PROGRESS_STAGES)
    assert all(payload["updated_at"] for payload in recorded_progress)


def test_reporter_publishes_truthful_operation_without_fabricated_counts(
    session_factory,
    recorded_progress: list[dict[str, Any]],
) -> None:
    reporter = ResolutionRunProgress(
        run_id=uuid.uuid4(),
        session_factory=session_factory,
    )
    reporter.stage("preflight")

    reporter.operation_start(
        "identifier_claim_backfill",
        label="Backfilling identifier claims",
        unit="rows",
    )
    started = recorded_progress[-1]["detail"]["operation_started_at"]
    reporter.checkpoint()

    detail = recorded_progress[-1]["detail"]
    assert detail == {
        "operation": "identifier_claim_backfill",
        "operation_label": "Backfilling identifier claims",
        "operation_unit": "rows",
        "operation_started_at": started,
    }
    reporter.operation_clear()
    assert recorded_progress[-1]["detail"] == {}


def test_queued_run_executes_with_stage_progress_in_order(
    db_session: Session,
    project: Project,
    session_factory,
    install_fake_adjudicator,
    recorded_progress: list[dict[str, Any]],
) -> None:
    install_fake_adjudicator()
    contract = _probabilistic_contract(project)
    db_session.add_all([*_same_name_pair(project), contract])
    db_session.commit()
    run = create_queued_resolution_run(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        run_to_convergence=False,
    )
    db_session.commit()
    assert run.status == RESOLUTION_RUN_QUEUED

    result = execute_queued_resolution_run(
        db_session,
        run_id=run.id,
        progress_session_factory=session_factory,
    )

    assert result is not None
    assert result.run.status == RESOLUTION_RUN_COMPLETED
    assert result.run.counts["auto_merge"] == 1
    # Stage transitions arrive in pipeline order (deduplicated re-entries).
    stages = [payload["stage"] for payload in recorded_progress]
    deduplicated = [
        stage for index, stage in enumerate(stages) if index == 0 or stage != stages[index - 1]
    ]
    assert deduplicated == [
        "preflight",
        "blocking",
        "scoring",
        "decisions",
        "apply",
        "finalize",
    ]
    # The one same-name pair was counted and scored.
    scoring_payloads = [p for p in recorded_progress if p["stage"] == "scoring"]
    assert scoring_payloads[-1]["detail"] == {"pairs_scored": 1, "pairs_total": 1}
    # The final persisted progress on the run row is the terminal finalize write.
    db_session.refresh(result.run)
    assert result.run.progress["stage"] == "finalize"
    assert result.run.progress["stage_index"] == len(RESOLUTION_PROGRESS_STAGES)
    assert "operation" not in result.run.progress["detail"]
    operations = [
        payload["detail"].get("operation")
        for payload in recorded_progress
        if payload["detail"].get("operation")
    ]
    deduplicated_operations = [
        operation
        for index, operation in enumerate(operations)
        if index == 0 or operation != operations[index - 1]
    ]
    assert deduplicated_operations == [
        "identity_statistics",
        "identifier_claim_backfill",
        "active_entity_count",
        "activation_candidates",
    ]


def test_fixpoint_reconciles_accepted_merge_with_two_active_endpoints(
    db_session: Session,
    project: Project,
    install_fake_adjudicator,
) -> None:
    install_fake_adjudicator()
    contract = _probabilistic_contract(project)
    winner, retired = _same_name_pair(project)
    db_session.add_all([contract, winner, retired])
    db_session.flush()
    accepted = _accepted_decision(project, winner=winner, retired=retired)
    db_session.add(accepted)
    root = create_queued_resolution_run(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        run_to_convergence=True,
    )
    db_session.commit()

    result = execute_queued_resolution_run(db_session, run_id=root.id)

    assert result is not None
    db_session.refresh(winner)
    db_session.refresh(retired)
    assert winner.archived_at is None
    assert retired.archived_at is not None
    assert result.run.counts["accepted_merge_reconciliations"] == 1
    assert result.run.counts["applied_auto_merge"] == 1
    assert result.run.counts["unapplied_accepted_merges"] == 0
    assert result.run.counts["resolution_complete"] is True


def test_fixpoint_rejects_reconciliation_with_stale_hard_identifier_evidence(
    db_session: Session,
    project: Project,
    install_fake_adjudicator,
) -> None:
    install_fake_adjudicator()
    contract = _probabilistic_contract(project)
    winner, retired = _same_name_pair(project)
    db_session.add_all([contract, winner, retired])
    db_session.flush()
    db_session.add(
        _accepted_decision(
            project,
            winner=winner,
            retired=retired,
            source_kind="hard_identifier",
        )
    )
    root = create_queued_resolution_run(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        run_to_convergence=True,
    )
    db_session.commit()

    with pytest.raises(IdentityResolutionError, match="stale hard-identifier decisions"):
        execute_queued_resolution_run(db_session, run_id=root.id)


def test_execute_skips_missing_and_non_queued_runs(
    db_session: Session,
    project: Project,
    install_fake_adjudicator,
) -> None:
    install_fake_adjudicator()
    contract = _probabilistic_contract(project)
    db_session.add(contract)
    db_session.commit()

    assert execute_queued_resolution_run(db_session, run_id=uuid.uuid4()) is None, (
        "a missing run must be dropped, not raised"
    )

    run = create_queued_resolution_run(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
    )
    run.status = RESOLUTION_RUN_COMPLETED
    db_session.add(run)
    db_session.commit()
    assert execute_queued_resolution_run(db_session, run_id=run.id) is None, (
        "a redelivered message must not re-execute a finished run"
    )


def test_clean_final_frontier_supersedes_older_contract_reviews_after_early_truncation(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    install_fake_adjudicator,
) -> None:
    install_fake_adjudicator()
    old_contract = _probabilistic_contract(project)
    old_contract.enabled = False
    current_contract = _probabilistic_contract(project)
    current_contract.version = 2
    db_session.add_all([old_contract, current_contract])
    db_session.flush()
    old_run = EntityResolutionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=old_contract.id,
        contract_version=old_contract.version,
        entity_type_name=old_contract.entity_type_name,
        status=RESOLUTION_RUN_COMPLETED,
    )
    db_session.add(old_run)
    db_session.flush()
    source, candidate = _same_name_pair(project)
    db_session.add_all([source, candidate])
    db_session.flush()
    stale_review = EntityResolutionDecision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="organization",
        pair_key=":".join(sorted((str(source.id), str(candidate.id)))),
        source_entity_id=source.id,
        candidate_entity_id=candidate.id,
        source_entity_snapshot={},
        candidate_entity_snapshot={},
        source_kind="learned_sample",
        evidence_label="insufficient_context",
        evidence_value="older contract review",
        status=RESOLUTION_DECISION_PROPOSED,
        resolution_run_id=old_run.id,
    )
    db_session.add(stale_review)
    root = create_queued_resolution_run(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=current_contract.id,
        run_to_convergence=True,
    )
    root.metadata_json = {
        **dict(root.metadata_json or {}),
        "resolution_cycle": {
            "state": "running",
            "passes": [
                {
                    "pass_number": 1,
                    "auto_merges": 0,
                    "applied_auto_merges": 0,
                    "candidate_pairs_truncated": True,
                    "saturated_entities": 0,
                    "revision_id": None,
                    "reservoir_multiplier": 1,
                    "review": 0,
                    "cannot_link": 0,
                    "specialization": 0,
                    "run_id": None,
                    "fresh_candidates": 10,
                    "blind_entities": 0,
                    "activation_gate_blocked": False,
                }
            ],
        },
    }
    db_session.add(root)
    db_session.commit()

    monkeypatch.setattr(
        "backend.modules.ontology.identity_resolution.fixpoint.resolve_to_fixpoint",
        lambda *_args, **_kwargs: FixpointResult(
            passes=[
                ResolutionPass(
                    pass_number=2,
                    auto_merges=0,
                    candidate_pairs_truncated=False,
                    saturated_entities=0,
                    revision_id=None,
                    fresh_candidates=0,
                ),
            ],
            converged=True,
            frontier_exhausted=True,
            complete=False,
        ),
    )

    result = execute_queued_resolution_run(db_session, run_id=root.id)

    assert result is not None
    db_session.refresh(stale_review)
    assert stale_review.status == RESOLUTION_DECISION_SUPERSEDED
    assert result.run.counts["pass_count"] == 2
    assert result.run.counts["candidate_frontier_exhausted"] is True
    assert result.run.counts["candidate_pairs_truncated"] is True
    assert result.run.counts["resolution_complete"] is False


def test_failed_execution_persists_failed_status(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    install_fake_adjudicator,
) -> None:
    install_fake_adjudicator()
    contract = _probabilistic_contract(project)
    db_session.add_all([*_same_name_pair(project), contract])
    db_session.commit()
    run = create_queued_resolution_run(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
    )
    db_session.commit()
    run_id = run.id

    import backend.modules.ontology.identity_resolution.runs.runs as resolution_runs

    def _boom(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("scoring exploded")

    monkeypatch.setattr(resolution_runs, "build_candidate_results", _boom)

    with pytest.raises(RuntimeError, match="scoring exploded"):
        execute_queued_resolution_run(db_session, run_id=run_id)

    failed = db_session.get(EntityResolutionRun, run_id)
    assert failed is not None
    assert failed.status == "failed"
    assert failed.error_text == INTERNAL
    assert failed.metadata_json["failure"]["message"] == "scoring exploded"


def test_reporter_checked_writes_raise_on_operator_cancel(
    db_session: Session,
    project: Project,
    session_factory,
    install_fake_adjudicator,
) -> None:
    from backend.models.knowledge.identity_resolution import RESOLUTION_RUN_CANCELLING
    from backend.modules.ontology.identity_resolution.runs.progress import (
        CANCELLED_STAGE,
    )
    from backend.modules.ontology.identity_resolution.types import (
        ResolutionRunCancelled,
    )

    install_fake_adjudicator()
    contract = _probabilistic_contract(project)
    db_session.add(contract)
    db_session.commit()
    run = create_queued_resolution_run(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
    )
    run.status = RESOLUTION_RUN_CANCELLING
    db_session.add(run)
    db_session.commit()
    reporter = ResolutionRunProgress(run_id=run.id, session_factory=session_factory)

    with pytest.raises(ResolutionRunCancelled):
        reporter.stage("preflight")
    with pytest.raises(ResolutionRunCancelled):
        reporter.checkpoint()
    with pytest.raises(ResolutionRunCancelled):
        reporter.scoring_total_add(5)

    # Terminal writes never probe: they run after the run is already persisted
    # as cancelled/completed and must not raise.
    reporter.cancelled()
    db_session.refresh(run)
    assert run.progress["stage"] == CANCELLED_STAGE
    reporter.finish()  # must not raise either


def test_actor_drops_invalid_run_id_without_raising() -> None:
    from backend.workers.entity_resolution import run_entity_resolution_actor

    # Malformed message: parsed before any DB/session work, logged and dropped.
    run_entity_resolution_actor.fn("not-a-uuid")


def test_embedding_stage_reports_entities_covered(
    session_factory,
    recorded_progress: list[dict[str, Any]],
) -> None:
    """The embedding stage must publish a denominator and a running count.

    Without them the UI can only draw a spinner and an elapsed clock: a 12k
    entity embed sat at a frozen 14% for twenty minutes, indistinguishable
    from a wedged run. The stage bar needs ``entities_embedded`` /
    ``entities_total`` the same way scoring needs pairs.
    """
    reporter = ResolutionRunProgress(
        run_id=uuid.uuid4(),
        session_factory=session_factory,
        min_write_interval_sec=0.0,
    )

    reporter.operation_start(
        "embedding_backfill",
        label="Backfilling entity embeddings",
        unit="entities",
    )
    reporter.embedding_total_set(12_228)
    reporter.embedding_progress_set(9_072)

    payload = recorded_progress[-1]
    assert payload["stage"] == "embedding"
    assert payload["detail"]["entities_total"] == 12_228
    assert payload["detail"]["entities_embedded"] == 9_072
    assert payload["detail"]["operation_completed"] == 9_072
    assert payload["detail"]["operation_total"] == 12_228


def test_embedding_progress_never_goes_backwards(
    session_factory,
    recorded_progress: list[dict[str, Any]],
) -> None:
    """The count is absolute, and the refresh is resumable. A later batch that
    reports a smaller running total (a resumed pass restarting its own
    counter) must not make the bar retreat."""
    reporter = ResolutionRunProgress(
        run_id=uuid.uuid4(),
        session_factory=session_factory,
        min_write_interval_sec=0.0,
    )

    reporter.embedding_total_set(100)
    reporter.embedding_progress_set(80)
    reporter.embedding_progress_set(10)

    assert recorded_progress[-1]["detail"]["entities_embedded"] == 80


def test_embedding_counters_ignore_nonsense(
    session_factory,
    recorded_progress: list[dict[str, Any]],
) -> None:
    reporter = ResolutionRunProgress(
        run_id=uuid.uuid4(),
        session_factory=session_factory,
        min_write_interval_sec=0.0,
    )
    reporter.stage("preflight")
    before = len(recorded_progress)
    reporter.embedding_total_set(0)
    reporter.embedding_progress_set(-5)
    assert len(recorded_progress) == before, "a zero total must not enter the embedding stage"


def test_operation_progress_set_writes_clamped_counts_and_needs_an_operation(
    session_factory,
    recorded_progress: list[dict[str, Any]],
) -> None:
    reporter = ResolutionRunProgress(
        run_id=uuid.uuid4(),
        session_factory=session_factory,
    )
    reporter.stage("finalize")
    writes_before = len(recorded_progress)

    # No operation in flight: nothing to report, nothing written.
    reporter.operation_progress_set(5)
    assert len(recorded_progress) == writes_before

    reporter.operation_start(
        "graph_archive_members",
        label="Retiring merged entities",
        unit="entities",
        total=3,
    )
    reporter.operation_progress_set(2)
    assert recorded_progress[-1]["detail"]["operation_completed"] == 2
    assert recorded_progress[-1]["detail"]["operation_total"] == 3
    # Never over-report past the declared total, never below zero.
    reporter.operation_progress_set(9)
    assert recorded_progress[-1]["detail"]["operation_completed"] == 3
    reporter.operation_progress_set(-1)
    assert recorded_progress[-1]["detail"]["operation_completed"] == 0
