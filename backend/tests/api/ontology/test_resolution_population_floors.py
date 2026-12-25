"""Project statistics admit complete distinct authorization floors without paging copies."""

import uuid
from unittest.mock import Mock

import pytest
from sqlalchemy import event, inspect

from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.knowledge.entity_resolution_decisions import EntityResolutionDecision
from backend.models.knowledge.identity_resolution import (
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.models.project_branches import ProjectBranch
from backend.modules.ontology.identity_resolution import decision_result_access as access
from backend.modules.ontology.identity_resolution.model_result_errors import ModelResultWithheld
from backend.modules.ontology.identity_resolution.model_result_origin import MODEL_RESULT_ORIGIN


def _decision(session, project, **values):
    row = EntityResolutionDecision(
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type_name="organization",
        pair_key=str(uuid.uuid4()),
        source_kind="test",
        evidence_label="Complete evidence",
        evidence_value="No omitted input",
        **values,
    )
    session.add(row)
    return row


def test_population_deduplicates_run_floor_without_loading_copied_evidence(
    db_session, project, admin_user, monkeypatch
):
    contract = EntityResolutionContract(
        project_id=project.id, tenant_id=project.tenant_id, entity_type_name="organization"
    )
    db_session.add(contract)
    db_session.flush()
    run = EntityResolutionRun(
        project_id=project.id,
        tenant_id=project.tenant_id,
        contract_id=contract.id,
        contract_version=1,
        entity_type_name="organization",
    )
    db_session.add(run)
    db_session.flush()
    for number in range(1001):
        _decision(
            db_session,
            project,
            resolution_run_id=run.id,
            prediction_metadata={"score": number},
            source_entity_snapshot={"large_evidence": "x" * 8192},
        )
    db_session.commit()
    project_id, tenant_id, run_id = project.id, project.tenant_id, run.id
    db_session.expunge_all()
    validated = Mock(wraps=access.require_decision_model_reads)
    floor = Mock()
    monkeypatch.setattr(access, "require_decision_model_reads", validated)
    monkeypatch.setattr(access, "require_resolution_run_model_reads", floor)
    statements = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        if "entity_resolution_decisions" in statement:
            statements.append(statement)

    event.listen(db_session.get_bind(), "before_cursor_execute", capture)
    try:
        access.require_project_decision_model_reads(
            db_session, project_id=project_id, tenant_id=tenant_id, user=admin_user
        )
    finally:
        event.remove(db_session.get_bind(), "before_cursor_execute", capture)
    assert validated.call_count == 1
    selected = validated.call_args.args[1]
    assert len(selected) == 1
    assert selected[0].resolution_run_id == run_id
    assert "source_entity_snapshot" in inspect(selected[0]).unloaded
    assert floor.call_args.args[1][0].id == run_id
    assert len(statements) == 1
    assert "MATERIALIZED" in statements[0]
    assert "source_entity_snapshot" not in statements[0]


def test_population_keeps_all_distinct_origins_beyond_one_batch(
    db_session, project, admin_user, monkeypatch
):
    for number in range(503):
        for copy in range(2):
            _decision(
                db_session,
                project,
                prediction_metadata={MODEL_RESULT_ORIGIN: {"identity": number}, "score": copy},
            )
    _decision(db_session, project, prediction_metadata={"unmanaged": True})
    db_session.commit()
    admitted = []
    batch_sizes = []

    def admit(session, rows, *, user):
        batch_sizes.append(len(rows))
        admitted.extend(row.prediction_metadata[MODEL_RESULT_ORIGIN]["identity"] for row in rows)

    monkeypatch.setattr(access, "require_decision_model_reads", admit)
    access.require_project_decision_model_reads(
        db_session, project_id=project.id, tenant_id=project.tenant_id, user=admin_user
    )
    assert sorted(admitted) == list(range(503))
    assert batch_sizes == [500, 3]


@pytest.mark.parametrize("origin", ["invalid", [], {"schema": "invalid"}])
def test_population_rejects_malformed_retained_origin_with_no_run_link(
    db_session, project, admin_user, origin
):
    _decision(db_session, project, prediction_metadata={MODEL_RESULT_ORIGIN: origin})
    db_session.commit()
    with pytest.raises(ModelResultWithheld) as error:
        access.require_project_decision_model_reads(
            db_session, project_id=project.id, tenant_id=project.tenant_id, user=admin_user
        )
    assert error.value.status_code == 409


def test_population_checks_only_the_selected_branch(db_session, project, admin_user):
    project_id, tenant_id = project.id, project.tenant_id
    branch = ProjectBranch(project_id=project_id, tenant_id=tenant_id, name="Other work")
    db_session.add(branch)
    db_session.flush()
    branch_id = branch.id
    with project_branch_scope(branch_id):
        _decision(db_session, project, prediction_metadata={MODEL_RESULT_ORIGIN: "invalid"})
        db_session.flush()
    db_session.commit()
    access.require_project_decision_model_reads(
        db_session, project_id=project_id, tenant_id=tenant_id, user=admin_user
    )
    with project_branch_scope(branch_id), pytest.raises(ModelResultWithheld) as error:
        access.require_project_decision_model_reads(
            db_session, project_id=project_id, tenant_id=tenant_id, user=admin_user
        )
    assert error.value.status_code == 409
