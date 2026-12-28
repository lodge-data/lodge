"""A person's save on a branch never waits for a background refresh of the project.

A branch edit copies the record it touches, and the copy takes over the record's
access. The save used to hold the project for that, so on a branch every save of
a synced project queued behind the whole refresh (40 seconds and more).
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Iterator

import pytest
from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from sqlmodel import Session

from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.core.db.lock_contention import is_lock_contention
from backend.core.ontology.branch_scope import (
    selected_branch_scope,
    visible_scoped_row_or_none,
)
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import OntologyOperationTypeDefinition
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.ontology.operations import (
    create_operation_run,
    create_operation_type,
    execute_operation_run,
)
from backend.modules.permissions.data_access.authority import Actor
from backend.modules.permissions.data_access.rule_store import create_rule
from backend.modules.permissions.data_access.rules import ClassificationRule
from backend.modules.permissions.data_access.store import intern_requirements
from backend.modules.permissions.data_access.tuples import AccessRequirements
from backend.tests.integration.apps.test_save_during_project_refresh import (
    Roster,
    _manage,
    background_refresh,
)
from backend.tests.integration.apps.test_save_during_project_refresh import roster as roster
from backend.tests.support.data_access import access_fixture as access_fixture

pytestmark = pytest.mark.integration


@pytest.fixture
def branch(roster: Roster) -> Iterator[uuid.UUID]:
    with roster.request() as session:
        _manage(session, roster)
        session.commit()
    with Session(roster.owner_engine) as session:
        row = ProjectBranch(
            tenant_id=roster.f.tenant,
            project_id=roster.f.project,
            name="Touchpoints",
            created_by=roster.person,
        )
        session.add(row)
        session.commit()
        branch_id = row.id
    with selected_branch_scope(branch_id):
        yield branch_id


@pytest.fixture
def move_stage(roster: Roster) -> uuid.UUID:
    """The action a pipeline board runs when a card is dropped on a column."""
    with Session(roster.owner_engine) as session:
        operation = create_operation_type(
            session,
            project=session.get(Project, roster.f.project),
            name="move_stage",
            display_name="Move stage",
            target_entity_type="athlete",
            parameter_schema={
                "type": "object",
                "required": ["stage"],
                "properties": {"stage": {"type": "string"}},
            },
            approval_policy={"requires_approval": False, "allow_auto_execute": True},
            execution_adapter="noop",
            effect_schema={
                "version": 1,
                "effects": [
                    {
                        "kind": "update_target_properties",
                        "properties": {"stage": {"parameter": "stage"}},
                    }
                ],
            },
            actor_id=roster.person,
        )
        session.commit()
        return operation.id


def _write_move(session: Session, roster: Roster, move_stage: uuid.UUID, stage: str) -> None:
    capabilities = BUILTIN_ROLE_CAPABILITIES["admin"]
    run = create_operation_run(
        session,
        operation_type=session.get(OntologyOperationTypeDefinition, move_stage),
        target_entity=visible_scoped_row_or_none(session, Entity, roster.athlete),
        parameters={"stage": stage},
        actor_id=roster.person,
        caller_capabilities=capabilities,
    )
    execute_operation_run(
        session, run=run, actor_id=roster.person, caller_capabilities=capabilities
    )
    assert run.status == "succeeded", run.result


def _move(roster: Roster, move_stage: uuid.UUID, stage: str) -> None:
    with roster.request() as session:
        _write_move(session, roster, move_stage, stage)
        session.commit()


def _stages(roster: Roster) -> dict[uuid.UUID | None, str | None]:
    """The athlete's stage on Main (``None``) and on each branch that has a copy."""
    with Session(roster.owner_engine) as session:
        rows = session.execute(
            text(
                "SELECT project_branch_id, properties->>'stage' FROM entities "
                "WHERE project_id=:p AND entity_type='athlete' AND canonical_name='Test Athlete'"
            ),
            {"p": roster.f.project},
        ).all()
    return {row[0]: row[1] for row in rows}


def test_the_first_move_finishes_while_a_refresh_holds_the_project(roster, move_stage, branch):
    with background_refresh(roster):
        started = time.monotonic()
        _move(roster, move_stage, "Contacted")
        assert time.monotonic() - started < 1.5
    assert _stages(roster) == {None: None, branch: "Contacted"}


def test_moving_back_and_forth_finishes_while_a_refresh_holds_the_project(
    roster, move_stage, branch
):
    _move(roster, move_stage, "Contacted")
    with background_refresh(roster):
        for stage in ("Identified", "Contacted", "Identified"):
            _move(roster, move_stage, stage)
    assert _stages(roster) == {None: None, branch: "Identified"}


def test_logging_a_touchpoint_finishes_while_a_refresh_holds_the_project(roster, branch):
    with background_refresh(roster), roster.request() as session:
        roster.record_touchpoint(session)
        session.commit()


def _restrict_stage(session: Session, roster: Roster) -> None:
    session.execute(text("SET LOCAL lock_timeout='300ms'"))
    required = intern_requirements(
        session, roster.f.project, AccessRequirements(markings=frozenset({roster.f.marking}))
    )
    session.execute(
        text(
            "SELECT lodge_private.set_access_field_contribution(:p,'lineage',:source,"
            "'entity',:id,'stage',:tuple)"
        ),
        {"p": roster.f.project, "source": uuid.uuid4(), "id": roster.athlete, "tuple": required},
    )


def test_restricting_a_field_waits_for_an_open_save_and_then_covers_its_copy(
    roster, move_stage, branch
):
    with roster.request() as session:
        _write_move(session, roster, move_stage, "Contacted")
        with pytest.raises(OperationalError) as refused:
            with Session(roster.owner_engine) as change:
                _restrict_stage(change, roster)
        assert is_lock_contention(refused.value)
        session.commit()
    with Session(roster.owner_engine) as change:
        _restrict_stage(change, roster)
        change.commit()
        protected = change.scalar(
            text(
                "SELECT v.value #>> '{}' FROM entity_restricted_properties v "
                "JOIN entities e ON e.id=v.entity_id "
                "WHERE e.project_branch_id=:b AND v.property_name='stage'"
            ),
            {"b": branch},
        )
    assert protected == "Contacted"
    assert _stages(roster) == {None: None, branch: None}


def test_a_move_that_an_access_rule_reads_stays_hidden_until_it_is_classified(
    roster, move_stage, branch
):
    with Session(roster.owner_engine) as session:
        rule = create_rule(
            session,
            roster.f.project,
            Actor(roster.person, administrator=True),
            name="Signed athletes",
            rule=ClassificationRule.model_validate(
                {
                    "selector": {"asset_kinds": ["entity"], "entity_types": ["athlete"]},
                    "scopes": [
                        {
                            "dimension_id": str(roster.f.dimension),
                            "values": {"source": "field", "path": ["properties", "stage"]},
                        }
                    ],
                }
            ),
        )
        rule_id = rule.id
        session.execute(
            text("DELETE FROM lodge_private.access_record_holds WHERE project_id=:p"),
            {"p": roster.f.project},
        )
        session.commit()
    _move(roster, move_stage, "Contacted")
    with Session(roster.owner_engine) as session:
        held_by = session.scalars(
            text(
                "SELECT h.rule_id FROM lodge_private.access_record_holds h "
                "JOIN entities e ON e.id=h.instance_id WHERE e.project_branch_id=:b "
                "AND e.entity_type='athlete'"
            ),
            {"b": branch},
        ).all()
    assert held_by == [rule_id]
