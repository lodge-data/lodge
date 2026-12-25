"""Entity-type counts read Main as its two arms and never count another branch.

After a layered merge, Main's entities are the base rows plus the merged
member branches' rows (docs/architecture/project-branch-layered-main.md). The type facet
counts both arms, each from ``ix_entities_active_branch_type``, and must not
count an unmerged branch's rows on Main.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlmodel import Session

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.modules.ontology.read_model_entities import active_entity_aggregates_by_type
from backend.tests.support.main_membership import create_branch, join_main

pytestmark = pytest.mark.usefixtures("acting_admin")

_NOW = datetime(2026, 9, 1, tzinfo=timezone.utc)


def _entities(session: Session, project: Project, *rows: tuple[str, datetime | None, bool]):
    for index, (entity_type, valid_from, archived) in enumerate(rows):
        session.add(
            Entity(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type=entity_type,
                canonical_name=f"{entity_type} {index}",
                valid_from=valid_from,
                archived_at=_NOW if archived else None,
            )
        )
    session.flush()


def _facet(session: Session, project: Project) -> dict[str, tuple[int, datetime | None]]:
    return {
        entity_type: (aggregate.count, aggregate.latest_at)
        for entity_type, aggregate in active_entity_aggregates_by_type(
            session, project_id=project.id, tenant_id=project.tenant_id
        ).items()
    }


def test_type_facet_counts_both_main_arms_and_no_other_branch(
    db_session: Session, project: Project
) -> None:
    _entities(
        db_session, project, ("team", _NOW, False), ("team", _NOW, False), ("team", _NOW, True)
    )
    member = create_branch(db_session, project, "merged-teams")
    sibling = create_branch(db_session, project, "unmerged-teams")
    with selected_branch_scope(member.id):
        _entities(
            db_session,
            project,
            ("team", _NOW + timedelta(days=2), False),
            ("player", _NOW + timedelta(days=1), False),
        )
    with selected_branch_scope(sibling.id):
        _entities(
            db_session,
            project,
            *[("team", _NOW + timedelta(days=9), False)] * 5,
            ("coach", _NOW, False),
        )
    db_session.commit()

    before_merge = _facet(db_session, project)
    assert {key: count for key, (count, _) in before_merge.items()} == {"team": 2}

    join_main(db_session, project, member)
    db_session.commit()

    on_main = _facet(db_session, project)
    assert on_main == {
        "team": (3, _NOW + timedelta(days=2)),
        "player": (1, _NOW + timedelta(days=1)),
    }

    # A branch sees Main (both arms) and its own rows.
    with selected_branch_scope(sibling.id):
        on_sibling = _facet(db_session, project)
    assert {key: count for key, (count, _) in on_sibling.items()} == {
        "team": 8,
        "player": 1,
        "coach": 1,
    }
