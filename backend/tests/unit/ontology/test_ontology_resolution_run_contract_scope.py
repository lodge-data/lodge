"""Resolution audit coverage must follow current contracts."""

from __future__ import annotations

import uuid

from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import (
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.e2e_path_audit.resolution import resolution_payload
from backend.modules.ontology.e2e_path_audit.resolution.run_coverage import (
    active_entity_types_without_latest_run,
)


def test_resolution_audit_requires_latest_run_for_current_contract(
    db_session: Session,
    project: Project,
) -> None:
    _entity(db_session, project, entity_type="publication", name="Trial paper")
    old_contract = _contract(db_session, project, entity_type="publication", version=1)
    current_contract = _contract(db_session, project, entity_type="publication", version=2)
    old_contract.enabled = False
    db_session.add(old_contract)
    _run(db_session, project, contract=old_contract, status="completed")
    db_session.commit()

    missing = active_entity_types_without_latest_run(db_session, project)

    assert missing == [
        {
            "entity_type_name": "publication",
            "active_entities": 1,
            "contract_strategy": "deterministic_only",
            "contract_id": str(current_contract.id),
        }
    ]


def test_resolution_audit_latest_runs_are_current_contract_keyed(
    db_session: Session,
    project: Project,
) -> None:
    _entity(db_session, project, entity_type="organization", name="Lovelace Lab")
    old_contract = _contract(db_session, project, entity_type="organization", version=1)
    current_contract = _contract(db_session, project, entity_type="organization", version=2)
    old_contract.enabled = False
    db_session.add(old_contract)
    _run(db_session, project, contract=old_contract, status="failed")
    current_run = _run(db_session, project, contract=current_contract, status="completed")
    db_session.commit()

    payload = resolution_payload(db_session, project, revision=None, limit=5)
    latest = payload["latest_runs_by_type"]

    assert len(latest) == 1
    assert latest[0]["entity_type_name"] == "organization"
    assert latest[0]["contract_id"] == str(current_contract.id)
    assert latest[0]["contract_version"] == current_contract.version
    assert latest[0]["status"] == current_run.status


def _entity(
    session: Session,
    project: Project,
    *,
    entity_type: str,
    name: str,
) -> Entity:
    entity = Entity(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type=entity_type,
        canonical_name=name,
    )
    session.add(entity)
    session.flush()
    return entity


def _contract(
    session: Session,
    project: Project,
    *,
    entity_type: str,
    version: int,
) -> EntityResolutionContract:
    contract = EntityResolutionContract(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=entity_type,
        version=version,
        strategy="deterministic_only",
        hard_identifier_namespaces=["doi"],
        activation_gate_config={"enabled": True},
    )
    session.add(contract)
    session.flush()
    return contract


def _run(
    session: Session,
    project: Project,
    *,
    contract: EntityResolutionContract,
    status: str,
) -> EntityResolutionRun:
    run = EntityResolutionRun(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        contract_version=contract.version,
        entity_type_name=contract.entity_type_name,
        status=status,
        engine="sql_deterministic",
        counts={"review": 0, "auto_merge": 0, "cannot_link": 0},
        metadata_json={"candidate_summary": {}},
    )
    session.add(run)
    session.flush()
    return run
