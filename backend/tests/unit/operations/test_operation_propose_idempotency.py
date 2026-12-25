"""Finding an already-open proposal, so a producer can skip it instead of dying.

The duplicate guard is unchanged and still default-on: two open runs of one
action against one target would mean the action happening twice. What changed
is that a producer can now ASK whether a target already has an open proposal
and skip that target, rather than raising and abandoning every other row.
"""

from __future__ import annotations

import pytest
from sqlmodel import Session

from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.core.ontology.branch_scope import project_branch_scope as ontology_project_branch_scope
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    EntityTypeDefinition,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.operations import (
    OpenOperationRunConflict,
    OperationValidationError,
    create_operation_run,
    create_operation_type,
)
from backend.modules.ontology.operations.run_idempotency import (
    assert_no_open_duplicate_operation,
    find_open_duplicate_operation,
)

pytestmark = pytest.mark.unit


def _seed_types(session: Session, project: Project) -> None:
    session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="parish",
            display_name="Parish",
            stratum=STRATUM_OPERATIONAL,
            properties=[],
            operational_config={
                "enabled": True,
                "initial_state": "unprofiled",
                "states": [
                    {"name": "unprofiled", "display_name": "Unprofiled"},
                    {"name": "profiled", "display_name": "Profiled"},
                ],
            },
        )
    )
    session.commit()


def _parish(session: Session, project: Project, name: str = "St. Example Parish") -> Entity:
    row = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="parish",
        canonical_name=name,
        properties={},
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


def _operation_type(session: Session, project: Project, admin_user):
    return create_operation_type(
        session,
        project=project,
        name="send_campaign_email",
        display_name="Send campaign email",
        target_entity_type="parish",
        parameter_schema={
            "type": "object",
            "required": ["subject"],
            "properties": {"subject": {"type": "string"}},
        },
        allowed_source_states=["unprofiled", "profiled"],
        resulting_state="profiled",
        # Requires approval, so the first proposal stays open -- the exact
        # state that used to wedge the pipeline.
        approval_policy={"requires_approval": True, "allow_auto_execute": False},
        actor_id=admin_user.id,
    )


def _propose(session, operation_type, parish, admin_user, *, subject="Advent"):
    return create_operation_run(
        session,
        operation_type=operation_type,
        target_entity=parish,
        parameters={"subject": subject},
        actor_id=admin_user.id,
        proposed_by_kind="managed_pipeline",
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )


def test_finds_the_open_run_blocking_a_second_proposal(
    db_session: Session, project: Project, admin_user
) -> None:
    _seed_types(db_session, project)
    parish = _parish(db_session, project)
    operation_type = _operation_type(db_session, project, admin_user)
    first = _propose(db_session, operation_type, parish, admin_user)
    db_session.commit()

    found = find_open_duplicate_operation(
        db_session, operation_type=operation_type, target_entity=parish
    )

    assert found is not None
    assert found.id == first.id
    assert found.status == "pending_approval"


def test_returns_none_when_the_target_has_no_open_run(
    db_session: Session, project: Project, admin_user
) -> None:
    """A target with nothing pending is exactly what a re-run must still act on."""
    _seed_types(db_session, project)
    parish = _parish(db_session, project)
    operation_type = _operation_type(db_session, project, admin_user)

    assert (
        find_open_duplicate_operation(
            db_session, operation_type=operation_type, target_entity=parish
        )
        is None
    )


def test_lookup_is_per_target(db_session: Session, project: Project, admin_user) -> None:
    _seed_types(db_session, project)
    proposed = _parish(db_session, project, "St. Mark")
    untouched = _parish(db_session, project, "St. Luke")
    operation_type = _operation_type(db_session, project, admin_user)
    _propose(db_session, operation_type, proposed, admin_user)
    db_session.commit()

    assert (
        find_open_duplicate_operation(
            db_session, operation_type=operation_type, target_entity=proposed
        )
        is not None
    )
    assert (
        find_open_duplicate_operation(
            db_session, operation_type=operation_type, target_entity=untouched
        )
        is None
    )


def test_the_guard_itself_still_rejects_a_duplicate(
    db_session: Session, project: Project, admin_user
) -> None:
    """Unchanged: nothing may create a second open run for one target."""
    _seed_types(db_session, project)
    parish = _parish(db_session, project)
    operation_type = _operation_type(db_session, project, admin_user)
    _propose(db_session, operation_type, parish, admin_user)
    db_session.commit()

    with pytest.raises(OpenOperationRunConflict) as exc_info:
        assert_no_open_duplicate_operation(
            db_session, operation_type=operation_type, target_entity=parish
        )
    assert exc_info.value.run_id is not None
    assert exc_info.value.status == "pending_approval"

    with pytest.raises(OperationValidationError):
        _propose(db_session, operation_type, parish, admin_user)


def test_a_branch_run_cannot_adopt_a_live_proposal(
    db_session: Session, project: Project, admin_user
) -> None:
    """An open Main proposal is invisible to a branch scoped duplicate lookup."""
    import uuid as _uuid

    _seed_types(db_session, project)
    parish = _parish(db_session, project)
    operation_type = _operation_type(db_session, project, admin_user)
    live = _propose(db_session, operation_type, parish, admin_user)
    db_session.commit()
    assert live.project_branch_id is None

    with ontology_project_branch_scope(_uuid.uuid4()):
        found = find_open_duplicate_operation(
            db_session, operation_type=operation_type, target_entity=parish
        )

    assert found is None
