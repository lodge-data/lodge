"""Server-side atomic property swaps for governed operations."""

from __future__ import annotations

import pytest
from sqlmodel import Session

from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    EntityTypeDefinition,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.operations import (
    OperationValidationError,
    create_operation_run,
    create_operation_type,
    execute_operation_run,
)

pytestmark = pytest.mark.unit


def _ranking_type(session: Session, project: Project) -> None:
    session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="athlete_ranking",
            display_name="Athlete Ranking",
            stratum=STRATUM_OPERATIONAL,
            operational_config={
                "enabled": True,
                "initial_state": "active",
                "states": [{"name": "active", "display_name": "Active"}],
            },
        )
    )
    session.commit()


def _ranking(session: Session, project: Project, name: str, position: int | None) -> Entity:
    properties = {"ranking_key": name}
    if position is not None:
        properties["rank_position"] = position
    ranking = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="athlete_ranking",
        canonical_name=name,
        properties=properties,
    )
    session.add(ranking)
    session.commit()
    session.refresh(ranking)
    return ranking


def _swap_operation(session: Session, project: Project, actor_id):
    return create_operation_type(
        session,
        project=project,
        name="swap_athlete_rank",
        display_name="Swap athlete rank",
        target_entity_type="athlete_ranking",
        parameter_schema={
            "type": "object",
            "properties": {"neighbor_entity_id": {"type": "string", "format": "uuid"}},
            "required": ["neighbor_entity_id"],
            "additionalProperties": False,
        },
        approval_policy={"requires_approval": False, "allow_auto_execute": True},
        execution_adapter="noop",
        effect_schema={
            "version": 1,
            "effects": [
                {
                    "kind": "swap_entity_properties",
                    "entity_ref": "param:neighbor_entity_id",
                    "properties": ["rank_position"],
                }
            ],
        },
        actor_id=actor_id,
    )


def test_property_swap_uses_locked_live_values_instead_of_client_totals(
    db_session: Session,
    project: Project,
    admin_user,
) -> None:
    _ranking_type(db_session, project)
    first = _ranking(db_session, project, "first", 1)
    second = _ranking(db_session, project, "second", 2)
    operation_type = _swap_operation(db_session, project, admin_user.id)

    run = create_operation_run(
        db_session,
        operation_type=operation_type,
        target_entity=first,
        parameters={"neighbor_entity_id": str(second.id)},
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
    )
    execute_operation_run(
        db_session,
        run=run,
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
    )
    db_session.commit()
    db_session.refresh(first)
    db_session.refresh(second)

    assert first.properties["rank_position"] == 2
    assert second.properties["rank_position"] == 1
    applied = run.result["graph_effects"]["applied"][0]
    assert applied["kind"] == "swap_entity_properties"
    assert applied["before"] == {"left": {"rank_position": 1}, "right": {"rank_position": 2}}
    assert applied["after"] == {"left": {"rank_position": 2}, "right": {"rank_position": 1}}


def test_property_swap_rejects_missing_values_without_partial_write(
    db_session: Session,
    project: Project,
    admin_user,
) -> None:
    _ranking_type(db_session, project)
    first = _ranking(db_session, project, "first", 1)
    second = _ranking(db_session, project, "second", None)
    operation_type = _swap_operation(db_session, project, admin_user.id)
    run = create_operation_run(
        db_session,
        operation_type=operation_type,
        target_entity=first,
        parameters={"neighbor_entity_id": str(second.id)},
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
    )

    with pytest.raises(OperationValidationError, match="both entities"):
        execute_operation_run(
            db_session,
            run=run,
            actor_id=admin_user.id,
            caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
        )
    db_session.rollback()
    db_session.refresh(first)
    db_session.refresh(second)
    assert first.properties["rank_position"] == 1
    assert "rank_position" not in second.properties


def test_property_swap_definition_requires_distinct_named_properties(
    db_session: Session,
    project: Project,
    admin_user,
) -> None:
    _ranking_type(db_session, project)
    with pytest.raises(OperationValidationError, match="unique property names"):
        create_operation_type(
            db_session,
            project=project,
            name="broken_swap",
            display_name="Broken swap",
            target_entity_type="athlete_ranking",
            approval_policy={"requires_approval": False, "allow_auto_execute": True},
            execution_adapter="noop",
            effect_schema={
                "version": 1,
                "effects": [
                    {
                        "kind": "swap_entity_properties",
                        "entity_ref": "param:neighbor_entity_id",
                        "properties": ["rank_position", "rank_position"],
                    }
                ],
            },
            actor_id=admin_user.id,
        )
