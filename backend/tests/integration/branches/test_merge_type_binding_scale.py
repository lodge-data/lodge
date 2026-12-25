"""A merge applies the type binding it promotes, whatever the type's size.

The type editor refuses to re-derive a type above its request cap, so an HTTP
request is never held for an unbounded pass. A merge runs in a worker: the same
cap once failed the recovery of a project whose ``game`` type held
more entities than that.
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from sqlmodel import Session, select

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.projects.projects import Project
from backend.modules.ontology.entity_types import time_binding
from backend.modules.ontology.entity_types.time_binding import (
    EntityCountTooLargeError,
    apply_time_binding_change,
)
from backend.modules.project_branches.merge_type_bindings import promote_type_bindings

pytestmark = pytest.mark.integration

_BINDING = {"valid_from_property": "tipoff"}


def _games(session: Session, project: Project, count: int) -> None:
    for index in range(count):
        session.add(
            Entity(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type="game",
                canonical_name=f"Game {index}",
                aliases=[],
                properties={"tipoff": f"2026-11-0{index + 1}"},
                source_locator={"url": f"https://example.test/game/{index}"},
            )
        )
    session.commit()


def test_a_request_refuses_a_type_above_the_cap(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(time_binding, "ENTITY_CAP", 1)
    _games(db_session, project, 2)

    with pytest.raises(EntityCountTooLargeError):
        apply_time_binding_change(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_type="game",
            previous_binding=None,
            next_binding=_BINDING,
        )


def test_a_merge_derives_every_window_above_the_request_cap(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(time_binding, "ENTITY_CAP", 1)
    _games(db_session, project, 2)
    game_type = EntityTypeDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="game",
        time_binding=_BINDING,
    )

    # The merge's own session, as ``execute_branch_run`` marks it.
    monkeypatch.setitem(db_session.info, "allow_project_branch_promotion", True)
    promote_type_bindings(db_session, game_type, previous_geo={}, previous_time={})
    db_session.commit()

    starts = sorted(
        entity.valid_from
        for entity in db_session.exec(
            select(Entity).where(Entity.project_id == project.id, Entity.entity_type == "game")
        ).all()
    )
    assert starts == [
        datetime(2026, 11, 1, tzinfo=timezone.utc),
        datetime(2026, 11, 2, tzinfo=timezone.utc),
    ]
