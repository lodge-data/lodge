"""Scalar and set-based profiles preserve complete protected source values."""

from __future__ import annotations

import pytest
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.modules.ontology.entity_profiles.service import (
    get_entity_profile,
    materialize_entity_profiles_for_ids,
)
from backend.modules.ontology.record_rendering import render_entity
from backend.modules.permissions.data_access.operation_gate import OperationRefused
from backend.tests.integration.access.test_operation_runs_access import _as, _protect_property
from backend.tests.integration.access.test_operation_runs_access import member as member
from backend.tests.support.guest_access import define_dimension, grant_principal
from backend.tests.unit.access.test_marking_write_protection import _entity

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("native", [False, True])
def test_materialization_requires_complete_inputs_and_keeps_protected_values(
    db_session: Session, project: Project, member: User, native: bool
) -> None:
    entity = _entity(db_session, project, salary=187654, city="Madison")
    keys = define_dimension(db_session, project, "profile-input", ["staff"])
    _protect_property(db_session, keys, entity, "salary", "staff")
    with _as(project, member) as principal:
        with pytest.raises(OperationRefused):
            with db_session.begin_nested():
                materialize_entity_profiles_for_ids(
                    db_session,
                    [entity.id],
                    actor_id=member.id,
                    generate_llm_summaries=False,
                    large_run=native,
                )
        grant_principal(db_session, keys, principal, "staff")
        materialize_entity_profiles_for_ids(
            db_session,
            [entity.id],
            actor_id=member.id,
            generate_llm_summaries=False,
            large_run=native,
        )
        profile = get_entity_profile(db_session, entity.id)
        assert profile.profile_properties["salary"] == 187654
        assert render_entity(db_session, entity)["properties"]["salary"] == 187654


def test_action_change_detection_compares_the_readable_protected_value(
    db_session: Session, project: Project, member: User
) -> None:
    from sqlmodel import select

    from backend.models.events.domain_events import DomainEvent
    from backend.modules.ontology.entity_profiles.ownership import apply_action_writeback
    from backend.tests.unit.operations.test_action_writeback_ownership import _operational_entity

    entity = _operational_entity(db_session, project)
    entity.properties = {**entity.properties, "salary": 187654}
    db_session.add(entity)
    db_session.flush()
    keys = define_dimension(db_session, project, "action-input", ["staff"])
    _protect_property(db_session, keys, entity, "salary", "staff")
    with _as(project, member) as principal:
        grant_principal(db_session, keys, principal, "staff")
        for value in (187654, 187655, 187655):
            apply_action_writeback(
                db_session,
                entity,
                properties={"salary": value},
                authority="principal",
                actor_id=member.id,
                operation_run_id=None,
            )
        events = list(
            db_session.exec(
                select(DomainEvent).where(
                    DomainEvent.asset_id == entity.id,
                    DomainEvent.verb == "ontology.object.property_changed",
                )
            )
        )
        assert len(events) == 1
        assert events[0].payload["changed"] == ["salary"]
        assert render_entity(db_session, entity)["properties"]["salary"] == 187655


def test_cached_record_from_another_principal_is_not_a_materialization_input(
    db_session: Session, project: Project, member: User
) -> None:
    from backend.modules.ontology.entity_profiles.service import ensure_entity_profile
    from backend.tests.support.guest_access import restrict_entity

    entity = _entity(db_session, project, salary=187654)
    keys = define_dimension(db_session, project, "profile-record", ["staff"])
    restrict_entity(db_session, keys, entity.id, "staff")
    with _as(project, member), pytest.raises(OperationRefused):
        ensure_entity_profile(db_session, entity, generate_llm_summary=False)
