"""Run row counters describe committed source rows, not batch stage units."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from unittest.mock import MagicMock

import pytest

from backend.core.runtime import Claimed
from backend.models.base import utcnow
from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun
from backend.modules.ontology.projection.async_runs import claim_materialization_run
from backend.modules.ontology.projection.materialization_progress import (
    MaterializationCancelled,
    MaterializationProgress,
)
from backend.modules.ontology.tabular_mapping.materialization import inserts
from backend.modules.ontology.tabular_mapping.materialization.state import MaterializedRows
from backend.tests.unit.tabular.test_tabular_materialization_run_lifecycle import _queued_run

pytestmark = pytest.mark.integration


def test_public_run_distinguishes_submission_from_worker_start(db_session, project):
    from backend.models.tables.tabular_ontology_schemas import TabularOntologyMaterializationRunRead

    run = _queued_run(db_session, project)
    run.started_at = utcnow() - timedelta(minutes=20)
    db_session.add(run)
    db_session.commit()
    queued = TabularOntologyMaterializationRunRead.model_validate(run).model_dump(mode="json")
    assert queued["first_claimed_at"] is None

    claim = claim_materialization_run(db_session, run_id=run.id)
    assert isinstance(claim, Claimed)
    db_session.commit()
    db_session.refresh(run)
    claimed = TabularOntologyMaterializationRunRead.model_validate(run).model_dump(mode="json")
    assert claimed["started_at"] == queued["started_at"]
    assert claimed["first_claimed_at"].endswith("Z")
    assert (
        datetime.fromisoformat(claimed["first_claimed_at"])
        - datetime.fromisoformat(claimed["started_at"])
    ).total_seconds() >= 20 * 60


def test_real_insert_callbacks_preserve_committed_source_progress(
    db_session, session_factory, project, monkeypatch
):
    run = _queued_run(db_session, project)
    run.phase_progress = {"stage": "cleaning_relationship_evidence", "completed": 99}
    run.stage = "cleaning_relationship_evidence"
    db_session.add(run)
    db_session.commit()
    claim = claim_materialization_run(db_session, run_id=run.id)
    assert run.phase_progress == {}
    assert run.stage == "starting"
    assert isinstance(claim, Claimed)
    db_session.commit()
    progress = MaterializationProgress(
        session_factory,
        run_id=run.id,
        lease_token=claim.lease_token,
    )
    progress.report("persisting_entities", 90_000, 450_000)

    def snapshot():
        db_session.expire_all()
        saved = db_session.get(TabularOntologyMaterializationRun, run.id)
        return saved.rows_processed, saved.rows_total, saved.stage

    monkeypatch.setattr(
        inserts, "prepare_materialization_identifier_claims", lambda session, rows: None
    )
    monkeypatch.setattr(inserts, "acquire_identifier_claim_scope_locks", lambda *_args: None)
    monkeypatch.setattr(inserts, "persist_materialization_identifier_claims", lambda *_args: None)
    monkeypatch.setattr(inserts, "persist_entity_tabular_contribution_values", lambda *_args: None)
    observed = []

    def report(stage, done, total):
        progress.report(stage, done, total)
        observed.append((stage, done, total, snapshot()))

    values = [
        {
            "id": uuid.uuid4(),
            "project_id": project.id,
            "tenant_id": project.tenant_id,
            "project_branch_id": None,
        }
    ] * 10_000
    inserts.persist_materialized_row_inserts(
        MagicMock(),
        MaterializedRows(
            pending_identifier_claim_values=values,
            pending_tabular_contribution_values=[{}] * 10_000,
        ),
        progress_callback=report,
    )
    assert observed == [
        (stage, 0, 10_000, (90_000, 450_000, stage))
        for stage in ("persisting_entity_contributions", "persisting_identifier_claims")
    ]

    # Preparation and post-row stages still publish activity, never source completion.
    for stage, done, total in (
        ("preparing_rows", 450_000, 450_000),
        ("projecting_entities", 110_000, 450_000),
        ("persisting_entity_values", 10_000, 10_000),
        ("resolving_relationship_target_entities", 999_999, 999_999),
        ("completion.mark_projection_stages", 8, 8),
    ):
        progress.report(stage, done, total)
        expected_stage = "persisting_entities" if stage == "persisting_entity_values" else stage
        assert snapshot() == (90_000, 450_000, expected_stage)
    progress.report("persisting_entities", 100_000, 450_000)
    assert snapshot() == (100_000, 450_000, "persisting_entities")
    # A fresh attempt cannot regress the already persisted cursor progress.
    restarted = MaterializationProgress(
        session_factory,
        run_id=run.id,
        lease_token=claim.lease_token,
    )
    restarted.report("persisting_entities", 0, 450_000)
    assert snapshot() == (100_000, 450_000, "persisting_entities")
    saved = db_session.get(TabularOntologyMaterializationRun, run.id)
    assert saved.active_stage_heartbeat_at is not None
    assert saved.phase_progress["stage"] == "persisting_entities"
    assert saved.phase_progress["completed"] == 0
    assert saved.phase_progress["total"] == 450_000
    # Cleanup counts are evidence, not source rows; an unknown total stays unknown.
    restarted.report("cleaning_relationship_evidence", 543_264, None)
    db_session.expire_all()
    saved = db_session.get(TabularOntologyMaterializationRun, run.id)
    assert saved.rows_processed == 100_000
    assert saved.phase_progress["completed"] == 543_264
    assert saved.phase_progress["total"] is None
    assert saved.active_stage_started_at is not None
    from backend.models.tables.tabular_ontology_schemas import TabularOntologyMaterializationRunRead

    payload = TabularOntologyMaterializationRunRead.model_validate(saved).model_dump(mode="json")
    assert payload["phase_progress"]["completed"] == 543_264
    assert payload["active_stage_started_at"].endswith("Z")
    assert payload["active_stage_heartbeat_at"].endswith("Z")
    assert "lease_token" not in payload
    saved.cancel_requested_at = utcnow()
    db_session.add(saved)
    db_session.commit()
    with pytest.raises(MaterializationCancelled):
        restarted.report("persisting_identifier_claims", 0, 10_000)


def test_preparation_discovers_total_without_claiming_committed_rows(
    db_session,
    session_factory,
    project,
):
    run = _queued_run(db_session, project)
    claim = claim_materialization_run(db_session, run_id=run.id)
    assert isinstance(claim, Claimed)
    db_session.commit()
    progress = MaterializationProgress(
        session_factory,
        run_id=run.id,
        lease_token=claim.lease_token,
    )
    progress.report("preparing_rows", 450_000, 450_000)
    db_session.expire_all()
    saved = db_session.get(TabularOntologyMaterializationRun, run.id)
    assert (saved.rows_processed, saved.rows_total) == (0, 450_000)
    assert saved.work_units_done == 450_000


@pytest.mark.parametrize("valid", [True, False, None])
def test_resume_generation_uses_only_its_verified_committed_prefix(
    db_session,
    session_factory,
    project,
    valid,
):
    from types import SimpleNamespace

    from backend.models.tables.tabular_ontology import TabularMaterializationRunCursor
    from backend.modules.ontology.tabular_mapping.materialization.resume import _load_resume_state

    run = _queued_run(db_session, project)
    claim = claim_materialization_run(db_session, run_id=run.id)
    assert isinstance(claim, Claimed)
    run.rows_processed = 120_000
    run.rows_total = 450_000
    db_session.add(run)
    if valid is not None:
        db_session.add(
            TabularMaterializationRunCursor(
                run_id=run.id,
                rows_committed=90_000,
                batch_seq=9,
                stream_fingerprint="matching" if valid else "invalid",
                head_row_keys_checksum="head",
                scratch_generation=uuid.uuid4(),
            )
        )
    db_session.commit()
    scratch = MagicMock()
    scratch.count_entities.return_value = 90_000
    scratch.count_keys.return_value = 0
    scratch.next_entity_ordinal.return_value = 90_000
    scratch.next_deferred_ordinal.return_value = 0
    state = _load_resume_state(
        db_session,
        run=run,
        mapping=None,
        datatable=None,
        tenant_id=project.tenant_id,
        rows=SimpleNamespace(count=450_000),
        context=SimpleNamespace(stream_fingerprint="matching", head_row_keys_checksum="head"),
        projection_envelope=SimpleNamespace(run_id=None),
        relationship_projection_envelope=None,
        scratch=scratch,
        phase_checkpoint=db_session.commit,
    )
    expected = 90_000 if valid else 0
    db_session.refresh(run)
    assert run.rows_processed == expected
    assert (state.skip_rows if state else 0) == expected
    progress = MaterializationProgress(
        session_factory,
        run_id=run.id,
        lease_token=claim.lease_token,
    )
    progress.report("preparing_rows", 450_000, 450_000)
    progress.report("persisting_entities", 0, 450_000)
    progress.report("persisting_identifier_claims", 0, 10_000)
    db_session.refresh(run)
    assert (run.rows_processed, run.rows_total) == (expected, 450_000)
