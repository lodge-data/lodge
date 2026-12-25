"""Every issued entity id resolves to the entity, its survivor or its tombstone (G1)."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import event, text
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.modules.ontology.entity_refs import (
    Deleted,
    Live,
    NotFound,
    Redirect,
    owning_project_id,
    resolve_entity_ref,
    resolve_entity_refs,
)
from backend.modules.ontology.entity_tombstones import TombstoneReason, tombstone_entities
from backend.tests.support.merged_entities import make_entities, merge_into

pytestmark = pytest.mark.integration


def _delete(db_session: Session, *entity_ids: uuid.UUID, reason=TombstoneReason.BRANCH_PURGED):
    tombstone_entities(db_session, entity_ids, reason=reason)
    db_session.execute(text("DELETE FROM entities WHERE id = ANY(:ids)"), {"ids": list(entity_ids)})
    db_session.commit()


def test_a_live_entity_resolves_to_itself(db_session: Session, project: Project) -> None:
    (entity,) = make_entities(db_session, project, 1)
    db_session.commit()

    ref = resolve_entity_ref(db_session, project_id=project.id, entity_id=entity.id)

    assert isinstance(ref, Live)
    assert ref.entity_id == entity.id


def test_a_merged_away_entity_redirects_to_its_survivor(
    db_session: Session, project: Project
) -> None:
    survivor, member = make_entities(db_session, project, 2)
    merge_into(db_session, project, survivor, member)

    assert resolve_entity_ref(db_session, project_id=project.id, entity_id=member.id) == Redirect(
        survivor.id
    )
    assert isinstance(
        resolve_entity_ref(db_session, project_id=project.id, entity_id=survivor.id), Live
    )


def test_a_deleted_entity_resolves_to_its_tombstone(db_session: Session, project: Project) -> None:
    (entity,) = make_entities(db_session, project, 1)
    db_session.commit()
    entity_id = entity.id
    _delete(db_session, entity_id)

    ref = resolve_entity_ref(db_session, project_id=project.id, entity_id=entity_id)

    assert isinstance(ref, Deleted)
    assert ref.reason == "branch_purged"
    assert ref.successor_id is None
    assert owning_project_id(db_session, entity_id) == project.id


def test_a_deleted_member_still_redirects_to_its_survivor(
    db_session: Session, project: Project
) -> None:
    """The membership outlives the member's row, so the id keeps naming the survivor."""

    survivor, member = make_entities(db_session, project, 2)
    merge_into(db_session, project, survivor, member)
    member_id, survivor_id = member.id, survivor.id
    _delete(db_session, member_id)

    ref = resolve_entity_ref(db_session, project_id=project.id, entity_id=member_id)
    assert isinstance(ref, Redirect)
    assert ref.survivor_id == survivor_id
    assert ref.deleted is not None and ref.deleted.reason == "branch_purged"


def test_an_unknown_id_or_one_from_another_project_is_not_found(
    db_session: Session, project: Project
) -> None:
    (entity,) = make_entities(db_session, project, 1)
    db_session.commit()

    assert (
        resolve_entity_ref(db_session, project_id=uuid.uuid4(), entity_id=entity.id) == NotFound()
    )
    unknown = uuid.uuid4()
    assert resolve_entity_ref(db_session, project_id=project.id, entity_id=unknown) == NotFound()


def test_an_id_with_no_row_and_no_tombstone_is_not_redirected(
    db_session: Session, project: Project
) -> None:
    """Membership alone never answers: an unreadable row looks exactly like a missing one."""

    survivor, member = make_entities(db_session, project, 2)
    merge_into(db_session, project, survivor, member)
    member_id = member.id
    db_session.execute(text("DELETE FROM entities WHERE id = :id"), {"id": member_id})
    db_session.commit()

    assert resolve_entity_ref(db_session, project_id=project.id, entity_id=member_id) == NotFound()


def test_the_batch_form_resolves_every_id_with_a_fixed_number_of_queries(
    db_session: Session, project: Project
) -> None:
    survivor, member, deleted, live = make_entities(db_session, project, 4)
    merge_into(db_session, project, survivor, member)
    deleted_id = deleted.id
    _delete(db_session, deleted_id)
    unknown = uuid.uuid4()

    def resolve(ids: list[uuid.UUID]) -> tuple[dict, int]:
        statements: list[str] = []

        def count(conn, cursor, statement, *args):
            statements.append(statement)

        engine = db_session.get_bind()
        event.listen(engine, "before_cursor_execute", count)
        try:
            return resolve_entity_refs(db_session, project_id=project.id, entity_ids=ids), len(
                statements
            )
        finally:
            event.remove(engine, "before_cursor_execute", count)

    resolve([live.id])  # warm per-session lookups so both counts see the same cache
    refs, small = resolve([survivor.id, member.id, deleted_id, live.id, unknown])
    assert {key: type(value) for key, value in refs.items()} == {
        survivor.id: Live,
        member.id: Redirect,
        deleted_id: Deleted,
        live.id: Live,
        unknown: NotFound,
    }
    _, large = resolve(
        [survivor.id, member.id, deleted_id, live.id, *(uuid.uuid4() for _ in range(40))]
    )
    assert large == small
