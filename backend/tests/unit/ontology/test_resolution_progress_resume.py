"""Progress monotonicity across candidate-partition restart."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.models.knowledge.identity_resolution import (
    RESOLUTION_RUN_RUNNING,
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.runs.progress import (
    ResolutionRunProgress,
)

pytestmark = pytest.mark.unit


def _persisted_progress(session: Session, run_id: uuid.UUID) -> dict:
    session.expire_all()
    run = session.get(EntityResolutionRun, run_id)
    assert run is not None
    return dict(run.progress or {})


def test_restart_preserves_visible_progress_until_restored_shards_catch_up(
    db_session: Session,
    project: Project,
    session_factory,
) -> None:
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="*",
        version=1,
        enabled=True,
        strategy="probabilistic_auto",
        splink_blocking_config={"allow_sql_only_blocking": True},
        candidate_storage_policy={},
        activation_gate_config={"enabled": False},
    )
    db_session.add(contract)
    db_session.flush()
    run = EntityResolutionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        contract_version=contract.version,
        entity_type_name="*",
        status=RESOLUTION_RUN_RUNNING,
        progress={
            "stage": "scoring",
            "stage_index": 4,
            "stage_total": 7,
            "detail": {
                "pass_number": 1,
                "pass_total": 100,
                "pairs_total": 100,
                "pairs_scored": 100,
            },
        },
    )
    db_session.add(run)
    db_session.commit()

    reporter = ResolutionRunProgress(
        run_id=run.id,
        session_factory=session_factory,
        min_write_interval_sec=0,
    )
    reporter.begin_pass(1, pass_total=100)
    reporter.stage("preflight")

    progress = _persisted_progress(db_session, run.id)
    assert progress["stage"] == "scoring"
    assert progress["detail"]["pairs_scored"] == 100

    reporter.partition_restored(scoreable_pairs=40)
    progress = _persisted_progress(db_session, run.id)
    assert progress["detail"]["pairs_scored"] == 100

    reporter.partition_restored(scoreable_pairs=60)
    reporter.scoring_total_add(20)
    reporter.scoring_scored_add(20)
    progress = _persisted_progress(db_session, run.id)
    assert progress["stage"] == "scoring"
    assert progress["detail"]["pairs_total"] == 120
    assert progress["detail"]["pairs_scored"] == 120
