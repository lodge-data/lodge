"""Terminal entity-resolution decisions across retries and convergence passes."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.candidates.embedding_blocking import (
    _existing_decision_pair_keys,
)
from backend.modules.ontology.identity_resolution.decisions.terminal_decisions import (
    protected_cannot_link_pair_actions,
)
from backend.tests.unit.ontology.resolution_terminal_decision_helpers import (
    make_contract,
    make_rejection,
    make_run,
)

pytestmark = pytest.mark.unit


def test_unfinished_run_replays_its_own_streamed_cannot_link(
    db_session: Session,
    project: Project,
) -> None:
    contract = make_contract(db_session, project)
    run = make_run(db_session, project, contract, status="running")
    decision = make_rejection(db_session, project, run, automated=True)

    assert decision.pair_key not in protected_cannot_link_pair_actions(
        db_session,
        run=run,
    )

    run.status = "completed"
    db_session.add(run)
    db_session.commit()

    assert decision.pair_key in protected_cannot_link_pair_actions(
        db_session,
        run=run,
    )


def test_failed_child_decisions_replay_only_within_the_same_cycle(
    db_session: Session,
    project: Project,
) -> None:
    contract = make_contract(db_session, project)
    cycle_run_id = uuid.uuid4()
    source_run = make_run(
        db_session,
        project,
        contract,
        status="failed",
        cycle_run_id=cycle_run_id,
    )
    retry_run = make_run(
        db_session,
        project,
        contract,
        status="running",
        cycle_run_id=cycle_run_id,
    )
    later_cycle_run = make_run(
        db_session,
        project,
        contract,
        status="running",
        cycle_run_id=uuid.uuid4(),
    )
    decision = make_rejection(db_session, project, source_run, automated=True)

    assert decision.pair_key not in protected_cannot_link_pair_actions(
        db_session,
        run=retry_run,
    )
    assert decision.pair_key in protected_cannot_link_pair_actions(
        db_session,
        run=later_cycle_run,
    )

    source_run.status = "completed"
    db_session.add(source_run)
    db_session.commit()

    assert decision.pair_key in protected_cannot_link_pair_actions(
        db_session,
        run=retry_run,
    )
    assert decision.pair_key not in protected_cannot_link_pair_actions(
        db_session,
        run=retry_run,
        include_automated=False,
    )
    assert _existing_decision_pair_keys(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="*",
        contract_id=contract.id,
        run=retry_run,
        pair_keys={decision.pair_key},
    ) == {decision.pair_key}


def test_failed_child_decisions_replay_on_the_same_evaluation_revision(
    db_session: Session,
    project: Project,
) -> None:
    contract = make_contract(db_session, project)
    cycle_run_id = uuid.uuid4()
    evaluation_revision_id = uuid.uuid4()
    source_run = make_run(
        db_session,
        project,
        contract,
        status="failed",
        cycle_run_id=cycle_run_id,
        evaluation_graph_revision_id=evaluation_revision_id,
    )
    retry_run = make_run(
        db_session,
        project,
        contract,
        status="running",
        cycle_run_id=cycle_run_id,
        evaluation_graph_revision_id=evaluation_revision_id,
    )
    changed_revision_run = make_run(
        db_session,
        project,
        contract,
        status="running",
        cycle_run_id=cycle_run_id,
        evaluation_graph_revision_id=uuid.uuid4(),
    )
    decision = make_rejection(db_session, project, source_run, automated=True)

    assert decision.pair_key in protected_cannot_link_pair_actions(
        db_session,
        run=retry_run,
    )
    assert _existing_decision_pair_keys(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="*",
        contract_id=contract.id,
        run=retry_run,
        pair_keys={decision.pair_key},
    ) == {decision.pair_key}
    assert decision.pair_key not in protected_cannot_link_pair_actions(
        db_session,
        run=changed_revision_run,
    )
    assert not _existing_decision_pair_keys(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="*",
        contract_id=contract.id,
        run=changed_revision_run,
        pair_keys={decision.pair_key},
    )


def test_root_run_decisions_replay_in_its_child_pass(
    db_session: Session,
    project: Project,
) -> None:
    contract = make_contract(db_session, project)
    root_run = make_run(db_session, project, contract, status="running")
    child_run = make_run(
        db_session,
        project,
        contract,
        status="running",
        cycle_run_id=root_run.id,
    )
    decision = make_rejection(db_session, project, root_run, automated=True)

    assert decision.pair_key not in protected_cannot_link_pair_actions(
        db_session,
        run=child_run,
    )

    root_run.status = "completed"
    db_session.add(root_run)
    db_session.commit()

    assert decision.pair_key in protected_cannot_link_pair_actions(
        db_session,
        run=child_run,
    )


def test_ann_existing_decision_filter_replays_unfinished_cycle_decisions(
    db_session: Session,
    project: Project,
) -> None:
    contract = make_contract(db_session, project)
    cycle_run_id = uuid.uuid4()
    source_run = make_run(
        db_session,
        project,
        contract,
        status="failed",
        cycle_run_id=cycle_run_id,
    )
    retry_run = make_run(
        db_session,
        project,
        contract,
        status="running",
        cycle_run_id=cycle_run_id,
    )
    decision = make_rejection(db_session, project, source_run, automated=True)

    assert not _existing_decision_pair_keys(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="*",
        contract_id=contract.id,
        run=retry_run,
        pair_keys={decision.pair_key},
    )

    source_run.status = "completed"
    db_session.add(source_run)
    db_session.commit()

    assert _existing_decision_pair_keys(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="*",
        contract_id=contract.id,
        run=retry_run,
        pair_keys={decision.pair_key},
    ) == {decision.pair_key}
