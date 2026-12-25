"""A branch-built profile of a Main record merges without losing Main's edits.

Reading a Main record on a branch rebuilds its profile there whenever the
branch changed what the profile is built from (here, a relationship). That
branch row is promoted at merge, so Main reads exactly what the branch read.
Its human edits and governed operation writes are folded from the ledger,
which merges on its own, so an edit Main made after the branch built its row,
or one the branch made, is never replaced by a stale copy.
"""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.projects.projects import Project
from backend.modules.ontology.entity_profiles.ownership import apply_action_writeback
from backend.modules.ontology.entity_profiles.service import (
    ensure_entity_profile,
    get_entity_profile,
    update_entity_profile_overrides,
)
from backend.modules.project_branches.foreign_target_triggers import (
    install_foreign_target_triggers,
)
from backend.tests.integration.branches.branch_merge_helpers import (
    commit_everything,
    graph_entity,
    merge,
    new_branch,
    raw_label,
)
from backend.tests.support.owner_privileges import schema_owner


def _main_record(session: Session, project: Project) -> tuple[uuid.UUID, uuid.UUID]:
    team = graph_entity(project, "Badgers")
    rival = graph_entity(project, "Wolverines")
    session.add_all([team, rival])
    session.flush()
    ensure_entity_profile(session, team, generate_llm_summary=False)
    session.commit()
    return team.id, rival.id


def _branch_builds_profile(
    session: Session,
    project: Project,
    branch_id: uuid.UUID,
    team_id: uuid.UUID,
    rival_id: uuid.UUID,
) -> uuid.UUID:
    with project_branch_scope(branch_id):
        session.add(
            EntityRelationship(
                tenant_id=project.tenant_id,
                project_id=project.id,
                from_entity_id=team_id,
                to_entity_id=rival_id,
                relationship_type="rival_of",
                properties={},
                source_locator={"url": "https://example.test/rivalry"},
            )
        )
        session.flush()
        team = session.get(Entity, team_id)
        profile = ensure_entity_profile(session, team, generate_llm_summary=False)
        session.commit()
        profile_id = profile.id
    assert raw_label(session, "entity_profiles", profile_id) == branch_id
    return profile_id


def _main_profile(session: Session, team_id: uuid.UUID):
    with project_branch_scope(None):
        return get_entity_profile(session, team_id)


@pytest.mark.integration
def test_branch_built_profile_merges_as_the_branch_read_it(
    db_session: Session, project: Project
) -> None:
    with schema_owner(db_session):
        install_foreign_target_triggers(db_session)
    team_id, rival_id = _main_record(db_session, project)
    branch = new_branch(db_session, project)
    branch_profile_id = _branch_builds_profile(db_session, project, branch.id, team_id, rival_id)

    commit_everything(db_session, branch)
    merge(db_session, branch)

    profile = _main_profile(db_session, team_id)
    assert profile is not None
    assert profile.id == branch_profile_id


@pytest.mark.integration
def test_main_edit_after_the_branch_built_its_profile_survives_merge(
    db_session: Session, project: Project
) -> None:
    with schema_owner(db_session):
        install_foreign_target_triggers(db_session)
    team_id, rival_id = _main_record(db_session, project)
    branch = new_branch(db_session, project)
    _branch_builds_profile(db_session, project, branch.id, team_id, rival_id)

    with project_branch_scope(None):
        team = db_session.get(Entity, team_id)
        update_entity_profile_overrides(
            db_session,
            team,
            actor_id=None,
            authority="system",
            summary="Edited on Main after the branch read it",
        )
        db_session.commit()

    commit_everything(db_session, branch)
    merge(db_session, branch)

    profile = _main_profile(db_session, team_id)
    assert profile is not None
    assert profile.user_overrides.get("summary") == "Edited on Main after the branch read it"
    assert profile.summary == "Edited on Main after the branch read it"


@pytest.mark.integration
def test_main_operation_write_after_the_branch_built_its_profile_survives_merge(
    db_session: Session, project: Project
) -> None:
    with schema_owner(db_session):
        install_foreign_target_triggers(db_session)
    team_id, rival_id = _main_record(db_session, project)
    branch = new_branch(db_session, project)
    _branch_builds_profile(db_session, project, branch.id, team_id, rival_id)

    with project_branch_scope(None):
        team = db_session.get(Entity, team_id)
        apply_action_writeback(
            db_session,
            team,
            properties={"latitude": 43.07, "longitude": -89.4},
            authority="system",
            actor_id=None,
            operation_run_id=None,
        )
        db_session.commit()

    commit_everything(db_session, branch)
    merge(db_session, branch)

    profile = _main_profile(db_session, team_id)
    assert profile is not None
    assert profile.action_writeback["properties"] == {"latitude": 43.07, "longitude": -89.4}
    assert set(profile.action_writeback["provenance"]) == {"latitude", "longitude"}
