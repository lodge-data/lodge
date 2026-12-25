"""Real independent transactions cannot lose edits during profile staging."""

import uuid
from contextvars import copy_context

import pytest
from sqlalchemy import text
from sqlmodel import Session, select

from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_profiles import EntityProfile
from backend.models.projects.projects import Project
from backend.modules.ontology.entity_profiles.native_bulk import materialize_profiles_set_based
from backend.modules.ontology.entity_profiles.native_execution import ProfilePageConflict
from backend.modules.ontology.entity_profiles.service import update_entity_profile_overrides
from backend.tests.integration.ontology.test_entity_profile_native_idempotency import (
    _install_native_profile_migration_helpers,  # noqa: F401
)
from backend.tests.support.acting_person import acting_as
from backend.tests.support.database_fixtures import DEFAULT_TEST_TENANT_ID


@pytest.fixture
def committed_entities(engine):
    # Separate sessions need committed fixtures, outside db_session's savepoint.
    with Session(engine) as session:
        owner = User(
            email=f"profile-race-{uuid.uuid4()}@test.local",
            display_name="Profile race",
            tenant_id=DEFAULT_TEST_TENANT_ID,
        )
        session.add(owner)
        session.flush()
        project = Project(
            name="Profile concurrency", owner_id=owner.id, tenant_id=DEFAULT_TEST_TENANT_ID
        )
        session.add(project)
        session.commit()
        project_id, owner_id = project.id, owner.id
    with acting_as(owner_id, DEFAULT_TEST_TENANT_ID), Session(engine) as session:
        entities = [
            Entity(
                project_id=project_id,
                tenant_id=DEFAULT_TEST_TENANT_ID,
                entity_type="account",
                canonical_name=name,
            )
            for name in ("Editable", "Other")
        ]
        session.add_all(entities)
        session.flush()
        ids = [entity.id for entity in entities]
        session.commit()
    try:
        with acting_as(owner_id, DEFAULT_TEST_TENANT_ID):
            yield ids
    finally:
        with Session(engine) as session:
            session.execute(text("DELETE FROM projects WHERE id = :id"), {"id": project_id})
            session.execute(text("DELETE FROM users WHERE id = :id"), {"id": owner_id})
            session.commit()


@pytest.mark.parametrize("existing", [False, True])
def test_concurrent_manual_edit_retries_staging_and_preserves_override(
    engine, committed_entities, existing
):
    entity_id = committed_entities[0]
    if existing:
        with Session(engine) as session:
            materialize_profiles_set_based(session, [entity_id])
            session.commit()
    attempts = 0

    def edit_after_staging(stage, _started, _items):
        nonlocal attempts
        if stage != "entity_profiles.stage_state":
            return
        attempts += 1
        if attempts != 1:
            return
        with Session(engine) as writer:
            writer.execute(text("SET LOCAL statement_timeout = '3s'"))
            entity = writer.get(Entity, entity_id)
            update_entity_profile_overrides(
                writer,
                entity,
                actor_id=None,
                authority="system",
                display_name="Concurrent manual name",
                properties={"rating": 42},
            )
            writer.commit()

    with Session(engine) as session:
        result = materialize_profiles_set_based(
            session, [entity_id], stage_recorder=edit_after_staging
        )
        session.commit()
        profile = session.exec(
            select(EntityProfile).where(EntityProfile.entity_id == entity_id)
        ).one()
        assert attempts == 2
        assert result.profiles_materialized == 0
        assert result.profiles_refreshed + result.profiles_reused == 1
        assert profile.user_overrides["display_name"] == "Concurrent manual name"
        assert profile.user_overrides["properties"] == {"rating": 42}
        assert profile.display_name == "Concurrent manual name"
        assert profile.freshness_status == "fresh"
        before = session.execute(
            text("SELECT xmin::text FROM entity_profiles WHERE entity_id=:id"), {"id": entity_id}
        ).scalar_one()
        assert materialize_profiles_set_based(session, [entity_id]).profiles_reused == 1
        after = session.execute(
            text("SELECT xmin::text FROM entity_profiles WHERE entity_id=:id"), {"id": entity_id}
        ).scalar_one()
        assert before == after


def test_conflict_limit_rolls_back_every_output_without_losing_writer(engine, committed_entities):
    edited_id, other_id = committed_entities
    with Session(engine) as session:
        materialize_profiles_set_based(session, committed_entities)
        session.execute(
            text("UPDATE entity_profiles SET freshness_status='stale' WHERE entity_id=:id"),
            {"id": other_id},
        )
        session.commit()
        original = session.execute(
            text("SELECT xmin::text FROM entity_profiles WHERE entity_id=:id"), {"id": other_id}
        ).scalar_one()
    attempts = 0

    def edit_every_attempt(stage, _started, _items):
        nonlocal attempts
        if stage != "entity_profiles.stage_state":
            return
        attempts += 1
        with Session(engine) as writer:
            writer.execute(
                text(
                    "UPDATE entity_profiles "
                    "SET user_overrides=jsonb_build_object('summary', :summary), "
                    "freshness_status='stale' WHERE entity_id=:id"
                ),
                {"id": edited_id, "summary": f"Writer revision {attempts}"},
            )
            writer.commit()

    with Session(engine) as session:
        with pytest.raises(ProfilePageConflict, match="all 3 attempts.*rolled back"):
            materialize_profiles_set_based(
                session, committed_entities, stage_recorder=edit_every_attempt
            )
        assert attempts == 3
        # The caller can still use its transaction; all page writes rolled back.
        other = session.execute(
            text("SELECT xmin::text, freshness_status FROM entity_profiles WHERE entity_id=:id"),
            {"id": other_id},
        ).one()
        assert tuple(other) == (original, "stale")
        edited = session.exec(
            select(EntityProfile).where(EntityProfile.entity_id == edited_id)
        ).one()
        assert edited.user_overrides == {"summary": "Writer revision 3"}
        assert edited.freshness_status == "stale"
        assert session.execute(text("SHOW enable_nestloop")).scalar_one() == "on"


def test_edit_committing_while_upsert_waits_is_detected_by_fresh_snapshot(
    engine, committed_entities
):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from time import monotonic, sleep

    entity_id = committed_entities[0]
    with Session(engine) as session:
        materialize_profiles_set_based(session, [entity_id])
        session.commit()
    ready = Event()
    attempts = 0
    with Session(engine) as session, ThreadPoolExecutor(max_workers=1) as executor:
        native_pid = session.execute(text("SELECT pg_backend_pid()")).scalar_one()

        def writer_during_upsert():
            with Session(engine) as writer:
                writer_pid = writer.execute(text("SELECT pg_backend_pid()")).scalar_one()
                writer.execute(
                    text(
                        "UPDATE entity_profiles SET user_overrides='{}'::jsonb "
                        "|| jsonb_build_object('summary', 'Committed during upsert'), "
                        "freshness_status='stale' WHERE entity_id=:id"
                    ),
                    {"id": entity_id},
                )
                ready.set()
                deadline = monotonic() + 5
                while monotonic() < deadline:
                    blockers = writer.execute(
                        text("SELECT pg_blocking_pids(:pid)"), {"pid": native_pid}
                    ).scalar_one()
                    if writer_pid in blockers:
                        writer.commit()
                        return
                    sleep(0.01)
                raise AssertionError("Native upsert never waited for the independent writer")

        future = None

        def start_writer(stage, _started, _items):
            nonlocal attempts, future
            if stage == "entity_profiles.stage_state":
                attempts += 1
                if attempts == 1:
                    future = executor.submit(copy_context().run, writer_during_upsert)
                    assert ready.wait(5)

        result = materialize_profiles_set_based(session, [entity_id], stage_recorder=start_writer)
        future.result(timeout=5)
        assert attempts == 2
        assert result.profiles_refreshed == 1
        profile = session.exec(
            select(EntityProfile).where(EntityProfile.entity_id == entity_id)
        ).one()
        assert profile.user_overrides == {"summary": "Committed during upsert"}
        assert profile.summary == "Committed during upsert"
        assert profile.freshness_status == "fresh"


def test_other_scope_profile_is_preserved_when_materializing_requested_scope(
    engine, committed_entities
):
    entity_id = committed_entities[0]
    with Session(engine) as session:
        materialize_profiles_set_based(session, [entity_id])
        session.commit()
        entity = session.get(Entity, entity_id)
        project = session.get(Project, entity.project_id)
        other_project = Project(
            name="Other profile scope", owner_id=project.owner_id, tenant_id=project.tenant_id
        )
        session.add(other_project)
        session.flush()
        session.execute(
            text("UPDATE entity_profiles SET project_id=:project WHERE entity_id=:id"),
            {"project": other_project.id, "id": entity_id},
        )
        before = session.execute(
            text("SELECT xmin::text FROM entity_profiles WHERE entity_id=:id"), {"id": entity_id}
        ).scalar_one()
        assert materialize_profiles_set_based(session, [entity_id]).profiles_materialized == 1
        other = session.execute(
            text(
                "SELECT xmin::text FROM entity_profiles WHERE entity_id=:id AND project_id=:project"
            ),
            {"id": entity_id, "project": other_project.id},
        ).scalar_one()
        assert other == before
        assert materialize_profiles_set_based(session, [entity_id]).profiles_reused == 1
