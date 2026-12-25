"""Retained output proofs survive interruption without publishing a baseline."""

import uuid
from copy import deepcopy

import pytest
from sqlalchemy import text
from sqlmodel import Session, select

from backend.models.tables.tabular_materialization_scratch import TabularMaterializationRunKey
from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun
from backend.modules.ontology.projection.materialization_semantics import (
    mapping_content_fingerprint,
)
from backend.modules.ontology.tabular_mapping.common import MappingValidation
from backend.modules.ontology.tabular_mapping.materialization import recovery_verification as worker
from backend.tests.integration.ontology.test_recovery_claim_values import seed_claim

pytestmark = pytest.mark.integration


def setup(session, project, monkeypatch):
    data, claim, _, _ = seed_claim(session, project, monkeypatch)
    run = session.exec(
        select(TabularOntologyMaterializationRun).where(
            TabularOntologyMaterializationRun.mapping_id == data["mapping"].id,
            TabularOntologyMaterializationRun.status == "queued",
        )
    ).one()
    # This fixture adds a namespace/claim after the admission fixture; pin that
    # final test configuration as admission would do for a real recovery.
    plan = deepcopy(run.execution_options["bounded_recovery"])
    plan["mapping_fingerprint"] = mapping_content_fingerprint(data["mapping"])
    run.execution_options = {**run.execution_options, "bounded_recovery": plan}
    run.status = "running"
    run.lease_token = uuid.uuid4()
    session.add(run)
    session.commit()
    validation = MappingValidation(
        entity_type="person",
        identity_columns=["playerid"],
        name_column=None,
        property_mappings=[],
        relationship_mappings=[],
        aggregation="time_series",
        time_series_properties=[{"property": "score"}],
    )
    return dict(
        run=run,
        mapping=data["mapping"],
        table=data["table"],
        validation=validation,
        projection_envelope=data["projection_envelope"],
        check_cancel=lambda: None,
        phase_checkpoint=session.commit,
        progress_callback=lambda *_: None,
    ), claim


def test_real_phase_verifies_values_and_records_counts_without_terminalizing(
    db_session, project, monkeypatch
):
    args, _ = setup(db_session, project, monkeypatch)
    assert worker.verify_retained_outputs(db_session, **args) == {"entities": 1, "claims": 1}
    run = args["run"]
    proof = run.execution_options["bounded_recovery"]["entity_verification"]
    assert proof["complete"] and len(proof["pages"]) == 1
    assert run.status == "running" and run.entity_count == run.row_count == 0


def interrupted(session, args):
    def committed_then_stopped():
        session.commit()
        raise RuntimeError("worker stopped after checkpoint")

    with pytest.raises(RuntimeError, match="worker stopped"):
        worker.verify_retained_outputs(
            session, **{**args, "phase_checkpoint": committed_then_stopped}
        )
    assert not args["run"].execution_options["bounded_recovery"]["entity_verification"]["complete"]


def test_resume_rechecks_revisions_and_reuses_unchanged_entity_proof(
    db_session, project, monkeypatch
):
    args, _ = setup(db_session, project, monkeypatch)
    interrupted(db_session, args)

    def should_not_recompare(*_args, **_kwargs):
        raise AssertionError("Unchanged checkpoint already proved these entity properties")

    monkeypatch.setattr(worker, "verify_retained_entity_page", should_not_recompare)
    assert worker.verify_retained_outputs(db_session, **args) == {"entities": 1, "claims": 1}


def test_resume_rejects_changed_previously_verified_entity(db_session, project, monkeypatch):
    args, claim = setup(db_session, project, monkeypatch)
    interrupted(db_session, args)
    with Session(db_session.get_bind()) as other:
        other.execute(
            text("UPDATE entities SET updated_at=updated_at+interval '1 second' WHERE id=:id"),
            {"id": claim.entity_id},
        )
        other.commit()
    with pytest.raises(ValueError, match="refusing stale proof"):
        worker.verify_retained_outputs(db_session, **args)


def test_unaccounted_claim_ledger_key_prevents_phase_completion(db_session, project, monkeypatch):
    args, _ = setup(db_session, project, monkeypatch)
    plan = args["run"].execution_options["bounded_recovery"]
    db_session.add(
        TabularMaterializationRunKey(
            run_id=plan["checkpoint_run_id"],
            generation=plan["scratch_generation"],
            kind="identifier_claim_id",
            key=str(uuid.uuid4()),
            is_new=False,
        )
    )
    db_session.commit()
    with pytest.raises(ValueError, match="unaccounted outputs"):
        worker.verify_retained_outputs(db_session, **args)
    assert not args["run"].execution_options["bounded_recovery"]["entity_verification"]["complete"]


def test_unleased_phase_is_refused(db_session, project, monkeypatch):
    args, _ = setup(db_session, project, monkeypatch)
    args["run"].lease_token = None
    with pytest.raises(ValueError, match="leased"):
        worker.verify_retained_outputs(db_session, **args)


def test_wrong_run_scope_is_refused(db_session, project, monkeypatch):
    args, _ = setup(db_session, project, monkeypatch)
    args["run"].tenant_id = None
    with pytest.raises(ValueError, match="mapping scope"):
        worker.verify_retained_outputs(db_session, **args)


def test_resume_rejects_tampered_summary_counts(db_session, project, monkeypatch):
    args, _ = setup(db_session, project, monkeypatch)
    interrupted(db_session, args)
    run = args["run"]
    options = deepcopy(run.execution_options)
    options["bounded_recovery"]["entity_verification"]["claims"] = 2
    run.execution_options = options
    db_session.add(run)
    db_session.commit()
    with pytest.raises(ValueError, match="counts differ"):
        worker.verify_retained_outputs(db_session, **args)


def test_resume_refuses_changed_projection_contract(db_session, project, monkeypatch):
    from dataclasses import replace

    args, _ = setup(db_session, project, monkeypatch)
    interrupted(db_session, args)
    args["projection_envelope"] = replace(args["projection_envelope"], confidence=0.5)
    with pytest.raises(ValueError, match="refusing stale proof"):
        worker.verify_retained_outputs(db_session, **args)
