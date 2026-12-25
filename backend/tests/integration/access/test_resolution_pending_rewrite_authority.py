"""An owed entity rewrite of protected records runs only under someone's current authority.

A merge with no signed-in person leaves Main's entity rewrite to the next
resolution run. The activating person, then the run's person, is tried; when
neither holds authority the run says so before it writes anything.
"""

import uuid

import pytest
from sqlalchemy import text
from sqlmodel import Session

import backend.modules.ontology.identity_resolution as ir
from backend.models.knowledge.identity_resolution import EntityGraphRevision
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.revisions.revision_read_model import (
    READ_MODEL_SYNC_KEY,
    read_model_is_pending,
)
from backend.modules.ontology.identity_resolution.revisions.revision_read_model_sync import (
    PendingRewriteNeedsAuthority,
    complete_pending_read_model,
)
from backend.tests.integration.access.test_access_grant_input_guard import _setup
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.tests.unit.ontology.test_identity_resolution_revision_activation import _merge_pairs


def _pending_rewrite_under_rules(engine, f) -> tuple[uuid.UUID, list[uuid.UUID]]:
    """Activate with no person and defer the rewrite, then protect the project's records."""
    with Session(engine) as session:
        project = session.get(Project, f.project)
        revision, _winners, members = _merge_pairs(session, project, pairs=2)
        ir.activate_entity_graph_revision(
            session,
            revision_id=revision.id,
            tenant_id=project.tenant_id,
            apply_read_model_in_transaction=False,
        )
        session.commit()
        revision_id, member_ids = revision.id, [member.id for member in members]
        _setup(session, f)
    return revision_id, member_ids


def _grant_authority(engine, f) -> None:
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO access_key_authorities(tenant_id,project_id,dimension_id,"
                "holder_kind,holder_id,may_grant) VALUES (:t,:p,:d,'user',:u,true)"
            ),
            {"t": f.tenant, "p": f.project, "d": f.dimension, "u": f.principal.principal_id},
        )


def _archived(engine, member_ids: list[uuid.UUID]) -> set[uuid.UUID]:
    with engine.connect() as connection:
        return set(
            connection.execute(
                text("SELECT id FROM entities WHERE id = ANY(:ids) AND archived_at IS NOT NULL"),
                {"ids": member_ids},
            ).scalars()
        )


def _finish(engine, f, run_actor_id: uuid.UUID | None) -> bool:
    with Session(engine) as session:
        return complete_pending_read_model(
            session, project_id=f.project, run_progress=None, run_actor_id=run_actor_id
        )


def _revision(engine, revision_id: uuid.UUID) -> EntityGraphRevision:
    with Session(engine) as session:
        revision = session.get(EntityGraphRevision, revision_id)
        assert revision is not None
        session.expunge(revision)
        return revision


def test_automatic_run_stops_before_writing_and_says_who_can_finish(owner_engine, access_fixture):
    f = access_fixture
    revision_id, member_ids = _pending_rewrite_under_rules(owner_engine, f)
    number = _revision(owner_engine, revision_id).revision_number

    with pytest.raises(PendingRewriteNeedsAuthority) as error:
        _finish(owner_engine, f, run_actor_id=None)

    assert str(error.value) == (
        f"Duplicates can't finish applying resolution #{number}. It merges records that "
        "this project's access rules depend on, and this run started automatically, so "
        "no one's authority covers those changes. Run Duplicates as someone who manages "
        "this project's access rules to finish it."
    )
    assert _archived(owner_engine, member_ids) == set()
    assert read_model_is_pending(_revision(owner_engine, revision_id))


def test_person_without_authority_is_told_who_can_finish(owner_engine, access_fixture):
    f = access_fixture
    revision_id, member_ids = _pending_rewrite_under_rules(owner_engine, f)

    with pytest.raises(PendingRewriteNeedsAuthority, match="person who started this run"):
        _finish(owner_engine, f, run_actor_id=uuid.UUID(f.principal.principal_id))

    assert _archived(owner_engine, member_ids) == set()
    assert read_model_is_pending(_revision(owner_engine, revision_id))


@pytest.mark.parametrize("holder", ["run_person", "activating_person"])
def test_a_person_with_authority_finishes_the_rewrite(owner_engine, access_fixture, holder):
    f = access_fixture
    revision_id, member_ids = _pending_rewrite_under_rules(owner_engine, f)
    _grant_authority(owner_engine, f)
    person = uuid.UUID(f.principal.principal_id)
    if holder == "activating_person":
        with owner_engine.begin() as connection:
            connection.execute(
                text("UPDATE entity_graph_revisions SET activated_by=:u WHERE id=:r"),
                {"u": person, "r": revision_id},
            )

    assert _finish(owner_engine, f, run_actor_id=person if holder == "run_person" else None)

    assert _archived(owner_engine, member_ids) == set(member_ids)
    state = _revision(owner_engine, revision_id).metadata_json[READ_MODEL_SYNC_KEY]
    assert state["status"] == "applied"
    assert state["applied_by"] == str(person)
