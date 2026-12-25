"""The queued API run is the durable controller for the complete frontier cycle."""

from __future__ import annotations

from backend.modules.ontology.identity_resolution.runs.run_requests import (
    REQUESTED_METADATA_KEY,
    create_queued_resolution_run,
)
from backend.tests.unit.ontology.test_resolution_run_progress import _probabilistic_contract


def test_queued_run_requests_convergence_by_default(
    db_session,
    project,
    install_fake_adjudicator,
) -> None:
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

    assert run.metadata_json[REQUESTED_METADATA_KEY] == {
        "apply_auto_merge": True,
        "run_to_convergence": True,
        "restart_project_from_source": False,
    }


def test_preview_can_explicitly_request_one_pass(
    db_session,
    project,
    install_fake_adjudicator,
) -> None:
    install_fake_adjudicator()
    contract = _probabilistic_contract(project)
    db_session.add(contract)
    db_session.commit()

    run = create_queued_resolution_run(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        apply_auto_merge=False,
        run_to_convergence=False,
    )

    assert run.metadata_json[REQUESTED_METADATA_KEY] == {
        "apply_auto_merge": False,
        "run_to_convergence": False,
        "restart_project_from_source": False,
    }


def test_queued_run_records_full_project_restart_request(
    db_session,
    project,
    install_fake_adjudicator,
) -> None:
    install_fake_adjudicator()
    contract = _probabilistic_contract(project)
    db_session.add(contract)
    db_session.commit()

    run = create_queued_resolution_run(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        restart_project_from_source=True,
    )

    assert run.metadata_json[REQUESTED_METADATA_KEY]["restart_project_from_source"] is True
