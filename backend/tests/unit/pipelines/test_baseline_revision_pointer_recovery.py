"""Main recovers when a branch has clobbered the active-revision pointer.

``projects.active_entity_graph_revision_id`` is a Main-scoped column, so a run
inside a branch stamps its own revision id there and Main's pointer is gone.
Read back from Main the id resolves to a row this scope cannot see, so the
guard concluded there was no active revision and tried to mint one -- into a
scope that already had one. ``uq_entity_graph_revision_one_active`` then fired,
and it fired every single time: on the archive project this made every Main
resolution run die at the compile step, permanently and by construction.
"""

from __future__ import annotations

import pytest
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.base import utcnow
from backend.models.knowledge.identity_resolution import (
    GRAPH_REVISION_ACTIVE,
    EntityGraphRevision,
)
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.revisions.revisions_lifecycle_ops import (
    ensure_baseline_entity_graph_revision,
)

pytestmark = pytest.mark.unit


def _active_revisions(session: Session, project: Project) -> list[EntityGraphRevision]:
    return list(
        session.exec(
            select(EntityGraphRevision)
            .where(col(EntityGraphRevision.project_id) == project.id)
            .where(col(EntityGraphRevision.status) == GRAPH_REVISION_ACTIVE)
        )
    )


def test_main_adopts_its_active_revision_when_the_pointer_names_a_branchs(
    db_session: Session,
    project: Project,
) -> None:
    """The archive failure, reproduced: pointer poisoned, Main must still resolve."""

    main_revision = ensure_baseline_entity_graph_revision(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
    )
    db_session.commit()

    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="agent-attempt",
        clock_at=utcnow(),
    )
    db_session.add(branch)
    db_session.commit()

    # The branch's own revision, authored in the branch's scope -- the write
    # guard refuses to mint a branch-owned row from Main.
    with selected_branch_scope(branch.id):
        branch_revision = EntityGraphRevision(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=branch.id,
            revision_number=2,
            status=GRAPH_REVISION_ACTIVE,
            label="branch revision",
            source_kind="baseline",
            activated_at=utcnow(),
        )
        db_session.add(branch_revision)
        db_session.commit()
        branch_revision_id = branch_revision.id

    # The poisoning itself: the pointer is an ordinary column on the Main-scoped
    # project row, so nothing stops it holding a branch's revision id. This is
    # the state the archive project was found in.
    project.active_entity_graph_revision_id = branch_revision_id
    db_session.add(project)
    db_session.commit()

    with selected_branch_scope(None):
        recovered = ensure_baseline_entity_graph_revision(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
        )
        db_session.commit()

    # Adopted, not minted: a second active revision for Main is exactly what the
    # unique constraint refuses, and what used to raise here.
    assert recovered.id == main_revision.id
    assert project.active_entity_graph_revision_id == main_revision.id
    assert (
        len([r for r in _active_revisions(db_session, project) if r.project_branch_id is None]) == 1
    )


def test_calling_it_twice_is_idempotent(
    db_session: Session,
    project: Project,
) -> None:
    """The ordinary path stays a no-op on the second call."""

    first = ensure_baseline_entity_graph_revision(
        db_session, tenant_id=project.tenant_id, project_id=project.id
    )
    db_session.commit()
    second = ensure_baseline_entity_graph_revision(
        db_session, tenant_id=project.tenant_id, project_id=project.id
    )
    db_session.commit()

    assert first.id == second.id
