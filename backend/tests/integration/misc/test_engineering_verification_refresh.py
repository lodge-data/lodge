from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import project_branch_scope
from backend.core.ops.tasks.ontology.engineering_verification_refresh import (
    refresh_due_engineering_verifications,
)
from backend.models.events.domain_events import DomainEvent
from backend.models.file_asset import FileAsset
from backend.models.knowledge.engineering_verification_refresh import (
    EngineeringVerificationRefreshState,
)
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import (
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.models.knowledge.site_models import SiteModelVersion
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.ontology.operations.external_task_verification import (
    requirement_revision_sha256,
)

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def _governed_scanner_fixture(project: Project):
    from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
    from backend.core.middleware.tenant_context import tenant_scope

    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(project.owner_id))),
    ):
        yield


def _verification_run(
    session: Session,
    *,
    project: Project,
    captured_at: datetime,
) -> tuple[OntologyOperationRun, Entity]:
    requirement = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="requirement",
        canonical_name="Operate inside the validated grade envelope",
        properties={"maximum_grade_deg": 15},
    )
    facility = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="facility",
        canonical_name="Governed test range",
    )
    evidence = FileAsset(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Grade test evidence",
        filename="grade-test.csv",
        content_type="text/csv",
        size_bytes=1,
        blob_key=f"tests/{uuid.uuid4()}/grade-test.csv",
        content_hash="c" * 64,
    )
    operation_type = OntologyOperationTypeDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"verify_grade_{uuid.uuid4().hex[:8]}",
        display_name="Verify grade envelope",
        target_entity_type="requirement",
        execution_adapter="resource_task",
    )
    session.add_all([requirement, facility, evidence, operation_type])
    session.flush()
    model = SiteModelVersion(
        tenant_id=project.tenant_id,
        project_id=project.id,
        facility_entity_id=facility.id,
        source_file_id=evidence.id,
        name="Test range model",
        version=1,
        source_format="glb",
        status="ready",
        manifest={"root": "model.glb", "paths": ["model.glb"]},
        activated_at=captured_at,
    )
    session.add(model)
    session.flush()
    assessment = {
        "schema": "lodge.engineering-verification-assessment.v1",
        "status": "passed",
        "evaluated_at": captured_at.isoformat(),
        "basis": {
            "site_model_id": str(model.id),
            "world_snapshot_id": str(uuid.uuid4()),
            "world_snapshot_captured_at": captured_at.isoformat(),
        },
        "criteria": [
            {
                "criterion_id": "grade-envelope",
                "status": "passed",
                "requirement": {
                    "entity_id": str(requirement.id),
                    "name": requirement.canonical_name,
                    "revision_sha256": requirement_revision_sha256(session, requirement),
                },
                "hazards": [],
                "method": "test",
                "metric": {"name": "maximum_roll_deg", "value": 14.0, "passed": True},
                "evidence": {"file_id": str(evidence.id), "sha256": evidence.content_hash},
                "maximum_snapshot_age_seconds": 3600,
            }
        ],
        "decision_effect": "evidence_only",
        "closure": {"status": "requires_human_disposition", "automatic": False},
    }
    run = OntologyOperationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        operation_type_id=operation_type.id,
        target_entity_id=requirement.id,
        status="succeeded",
        result={"resource_task": {"external_task": {"verification_assessment": assessment}}},
    )
    session.add(run)
    session.flush()
    return run, requirement


def test_refresh_scanner_persists_and_emits_once_per_changed_basis(
    db_session: Session,
    project: Project,
) -> None:
    captured_at = datetime(2026, 9, 20, 6, tzinfo=timezone.utc)
    run, requirement = _verification_run(
        db_session,
        project=project,
        captured_at=captured_at,
    )

    initial = refresh_due_engineering_verifications(
        db_session,
        checked_at=captured_at + timedelta(minutes=1),
    )
    db_session.flush()

    assert initial == {"checked": 1, "changed": 1, "events": 0, "malformed": 0}
    state = db_session.exec(
        select(EngineeringVerificationRefreshState).where(
            EngineeringVerificationRefreshState.operation_run_id == run.id
        )
    ).one()
    assert state.status == "current"

    requirement.properties = {"maximum_grade_deg": 12}
    requirement.updated_at = captured_at + timedelta(minutes=10)
    db_session.add(requirement)
    db_session.flush()
    stale = refresh_due_engineering_verifications(
        db_session,
        checked_at=captured_at + timedelta(minutes=17),
    )
    db_session.flush()

    assert stale == {"checked": 1, "changed": 1, "events": 1, "malformed": 0}
    db_session.refresh(state)
    assert state.status == "refresh_required"
    assert state.reasons[0]["reason"] == "requirement_revised"
    assert state.reasons[0]["current_revision_sha256"] == requirement_revision_sha256(
        db_session, requirement
    )

    unchanged = refresh_due_engineering_verifications(
        db_session,
        checked_at=captured_at + timedelta(minutes=33),
    )
    db_session.flush()
    assert unchanged == {"checked": 1, "changed": 0, "events": 0, "malformed": 0}
    events = db_session.exec(
        select(DomainEvent).where(
            DomainEvent.verb == "ontology.verification.refresh_required",
            col(DomainEvent.asset_id) == run.id,
        )
    ).all()
    assert len(events) == 1
    assert events[0].payload["automatic_reassessment"] is False
    assert events[0].payload["automatic_approval"] is False


def test_branch_scanner_discovers_package_without_prior_refresh_state(
    db_session: Session,
    project: Project,
) -> None:
    checked_at = datetime(2026, 9, 20, 7, tzinfo=timezone.utc)
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"verification-{uuid.uuid4().hex[:8]}",
        clock_at=checked_at,
    )
    db_session.add(branch)
    db_session.commit()

    with project_branch_scope(branch.id):
        run, _requirement = _verification_run(
            db_session,
            project=project,
            captured_at=checked_at,
        )
        result = refresh_due_engineering_verifications(
            db_session,
            checked_at=checked_at + timedelta(minutes=1),
        )
        db_session.flush()
        state = db_session.exec(
            select(EngineeringVerificationRefreshState).where(
                EngineeringVerificationRefreshState.operation_run_id == run.id
            )
        ).one()

    assert result == {"checked": 1, "changed": 1, "events": 0, "malformed": 0}
    assert state.project_branch_id == branch.id
    assert state.status == "current"
