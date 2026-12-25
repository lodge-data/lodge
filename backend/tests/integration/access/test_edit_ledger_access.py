"""Ledger rows answer to the access of the values they hold, and existing edits are backfilled."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.modules.ontology.entity_ledger.fold import fold_action_writeback, fold_user_overrides
from backend.modules.ontology.entity_ledger.store import load_ledger_rows
from backend.modules.ontology.entity_profiles.service import update_entity_profile_overrides
from backend.tests.integration.access.test_operation_runs_access import _as
from backend.tests.integration.access.test_operation_runs_access import member as member
from backend.tests.support.database_roles import owner_role
from backend.tests.support.guest_access import define_dimension, restrict_entity

pytestmark = pytest.mark.integration


def _entity(session: Session, project: Project) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Pat Doe",
        properties={"city": "Madison"},
    )
    session.add(entity)
    session.flush()
    return entity


def _ledger_count(session: Session, entity: Entity) -> int:
    return session.execute(
        text(
            "SELECT count(*) FROM ontology_entity_contributions "
            "WHERE source_asset_kind IN ('human_edit', 'operation') AND source_asset_id = :id"
        ),
        {"id": entity.id},
    ).scalar_one()


def test_a_restricted_entitys_ledger_rows_are_hidden_from_a_caller_without_access(
    db_session: Session, project: Project, member: User
) -> None:
    entity = _entity(db_session, project)
    update_entity_profile_overrides(
        db_session, entity, actor_id=None, authority="system", properties={"salary": 187654}
    )
    with owner_role(db_session):
        assert _ledger_count(db_session, entity) == 1
    keys = define_dimension(db_session, project, "ledger-record", ["staff"])
    restrict_entity(db_session, keys, entity.id, "staff")
    with _as(project, member):
        assert _ledger_count(db_session, entity) == 0
    with owner_role(db_session):
        assert _ledger_count(db_session, entity) == 1


def test_an_unrestricted_entitys_ledger_rows_stay_readable(
    db_session: Session, project: Project, member: User
) -> None:
    entity = _entity(db_session, project)
    update_entity_profile_overrides(
        db_session, entity, actor_id=None, authority="system", summary="Open"
    )
    with _as(project, member):
        assert _ledger_count(db_session, entity) == 1


def test_backfill_turns_existing_overrides_and_action_writes_into_ledger_rows(
    db_session: Session, project: Project
) -> None:
    entity = _entity(db_session, project)
    overrides = {
        "display_name": "Patricia Doe",
        "properties": {"tier": "gold", "city": None},
        "updated_by": str(uuid.uuid4()),
        "updated_at": "2026-01-02T03:04:05+00:00",
    }
    action = {
        "properties": {"review_status": "approved"},
        "provenance": {
            "review_status": {
                "operation_run_id": None,
                "actor_id": None,
                "written_at": "2026-01-03T00:00:00+00:00",
                "suppressed_by_user_override": False,
            }
        },
    }
    with owner_role(db_session):
        db_session.execute(
            text(
                "INSERT INTO entity_profiles (id, created_at, updated_at, tenant_id, project_id, "
                "entity_id, display_name, summary, user_overrides, action_writeback, "
                "source_fingerprint, materialized_at) VALUES (gen_random_uuid(), now(), now(), "
                ":tenant, :project, :entity, 'Pat', '', CAST(:o AS jsonb), CAST(:a AS jsonb), "
                "'', now())"
            ),
            {
                "tenant": project.tenant_id,
                "project": project.id,
                "entity": entity.id,
                "o": __import__("json").dumps(overrides),
                "a": __import__("json").dumps(action),
            },
        )
        written = db_session.execute(
            text("SELECT lodge_private.backfill_edit_ledger(:project)"), {"project": project.id}
        ).scalar_one()
        again = db_session.execute(
            text("SELECT lodge_private.backfill_edit_ledger(:project)"), {"project": project.id}
        ).scalar_one()
        derived = db_session.execute(
            text(
                "SELECT lodge_ledger_user_overrides(:id, NULL), "
                "lodge_ledger_action_writeback(:id, NULL)"
            ),
            {"id": entity.id},
        ).one()
        rows = load_ledger_rows(db_session, [entity])[entity.id]
    assert written == 4 and again == 0
    assert fold_user_overrides(rows) == overrides == derived[0]
    assert fold_action_writeback(rows) == action == derived[1]


@pytest.mark.parametrize("native", [False, True])
def test_a_profile_rebuilt_after_deletion_takes_its_layers_from_the_ledger(
    db_session: Session, project: Project, member: User, native: bool
) -> None:
    from backend.modules.ontology.entity_profiles.ownership import apply_action_writeback
    from backend.modules.ontology.entity_profiles.service import (
        get_entity_profile,
        materialize_entity_profiles_for_ids,
    )

    entity = _entity(db_session, project)
    update_entity_profile_overrides(
        db_session, entity, actor_id=None, authority="system", summary="Kept", display_name="Pat D."
    )
    apply_action_writeback(
        db_session,
        entity,
        properties={"review_status": "approved"},
        authority="system",
        actor_id=None,
        operation_run_id=None,
    )
    before = get_entity_profile(db_session, entity.id)
    overrides, actions = dict(before.user_overrides), dict(before.action_writeback)
    with owner_role(db_session):
        db_session.execute(
            text("DELETE FROM entity_profiles WHERE entity_id = :id"), {"id": entity.id}
        )
    db_session.expire_all()
    with _as(project, member):
        materialize_entity_profiles_for_ids(
            db_session, [entity.id], generate_llm_summaries=False, large_run=native
        )
    after = get_entity_profile(db_session, entity.id)
    assert after.user_overrides == overrides
    assert after.action_writeback == actions
