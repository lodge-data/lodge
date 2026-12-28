"""Opening or editing a record never waits for a model; a worker writes the summary."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_profiles import EntityProfile
from backend.models.projects.projects import Project
from backend.modules.ontology.entity_profiles import summary as summaries
from backend.modules.ontology.entity_profiles.service import (
    ensure_entity_profile,
    ensure_profile_and_summary_state,
    update_entity_profile_overrides,
)
from backend.modules.ontology.entity_profiles.summary_refresh import refresh_profile_summary
from backend.workers import profile_summaries


@pytest.fixture
def asked(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Every record the model was asked about; it answers with the name it was given."""

    calls: list[str] = []

    def answer(session: Session, entity: Entity, *args: object, **kwargs: object) -> str:
        calls.append(entity.canonical_name)
        return f"Written about {entity.canonical_name}."

    monkeypatch.setenv(summaries.PROFILE_SUMMARY_LLM_ENV, "on")
    monkeypatch.setattr(summaries, "llm_generated_summary", answer)
    return calls


@pytest.fixture
def record(db_session: Session, project: Project) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="site",
        canonical_name="Alder",
        aliases=[],
        properties={"stage": "new"},
        mention_count=1,
    )
    db_session.add(entity)
    db_session.commit()
    return entity


def test_read_and_edit_serve_current_values_without_a_model(
    db_session: Session, record: Entity, asked: list[str]
) -> None:
    profile, pending = ensure_profile_and_summary_state(db_session, record)
    assert profile.profile_properties["stage"] == "new"
    update_entity_profile_overrides(
        db_session, record, actor_id=None, authority="system", properties={"stage": "contacted"}
    )
    profile = ensure_entity_profile(db_session, record)

    assert profile.profile_properties["stage"] == "contacted"
    assert pending
    assert asked == []


def test_the_worker_asks_once_and_the_next_read_keeps_its_answer(
    db_session: Session, record: Entity, asked: list[str]
) -> None:
    ensure_entity_profile(db_session, record)
    assert refresh_profile_summary(db_session, record.id)
    assert not refresh_profile_summary(db_session, record.id)

    profile, pending = ensure_profile_and_summary_state(db_session, record)
    assert profile.summary == "Written about Alder."
    assert not pending
    assert asked == ["Alder"]


def test_a_failing_model_is_not_asked_again_until_the_record_changes(
    db_session: Session, record: Entity, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(summaries.PROFILE_SUMMARY_LLM_ENV, "on")
    monkeypatch.setattr(summaries, "llm_generated_summary", lambda *args, **kwargs: None)
    plain = ensure_entity_profile(db_session, record).summary
    assert refresh_profile_summary(db_session, record.id)

    profile, pending = ensure_profile_and_summary_state(db_session, record)
    assert profile.summary == plain
    assert not pending


def test_an_edit_made_while_the_model_thinks_is_kept(
    db_session: Session, record: Entity, monkeypatch: pytest.MonkeyPatch
) -> None:
    def edited_meanwhile(session: Session, entity: Entity, *args: object, **kw: object) -> str:
        session.execute(
            text(
                'UPDATE entities SET properties = \'{"stage": "won"}\', updated_at = now() '
                "WHERE id = :id"
            ),
            {"id": entity.id},
        )
        return "Written about the old stage."

    monkeypatch.setenv(summaries.PROFILE_SUMMARY_LLM_ENV, "on")
    monkeypatch.setattr(summaries, "llm_generated_summary", edited_meanwhile)
    ensure_entity_profile(db_session, record)
    assert not refresh_profile_summary(db_session, record.id)

    db_session.expire_all()
    profile: EntityProfile = ensure_entity_profile(db_session, db_session.get(Entity, record.id))
    assert profile.profile_properties["stage"] == "won"
    assert profile.summary != "Written about the old stage."


@pytest.mark.parametrize("branch_id", [None, uuid.uuid4()])
def test_the_job_carries_the_branch_the_record_was_read_in(
    branch_id: uuid.UUID | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent: list[tuple[object, ...]] = []
    actor = profile_summaries.refresh_record_profile_summary
    monkeypatch.setattr(actor, "send", lambda *args: sent.append(args))
    entity_id = uuid.uuid4()
    with selected_branch_scope(branch_id):
        profile_summaries.enqueue_profile_summary(entity_id)

    assert sent == [(str(entity_id), str(branch_id) if branch_id else None)]
