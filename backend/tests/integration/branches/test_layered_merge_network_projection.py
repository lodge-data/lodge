"""Main's network projection after a layered merge shows Main's rows, not the evicted ones.

A layered merge moves every working copy (and all uncommitted work) to the
merge's hidden residual branch and joins the branch to Main through
``project_main_members``. The next build of Main's network projection must
drop any node whose entity now lives on the residual branch and show the Main
row the working copy stood in for.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import text
from sqlmodel import Session, select

from backend.api.network.projection_state import _projection_status
from backend.core.network.projections import materialize_network_graph_projection
from backend.core.network.projections.layer_scope import GraphLayer, graph_layer_scope
from backend.core.network.projections.store import load_network_graph_projection
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.project_branches import ProjectBranch, ProjectBranchChange
from backend.models.projects.projects import Project
from backend.modules.project_branches.adoption_triggers import install_adoption_triggers
from backend.modules.project_branches.branches import commit_staged_changes, stage_changes
from backend.modules.project_branches.copy_on_write import (
    ensure_working_copy,
    record_working_copy_change,
)
from backend.modules.project_branches.foreign_target_triggers import (
    install_foreign_target_triggers,
)
from backend.tests.support.layered_merge_fixture import (
    build_layered_merge_fixture,
    run_layered_merge,
    run_merge,
)
from backend.tests.support.layered_merge_rows import LayeredMergeFixture, entity_row
from backend.tests.support.owner_privileges import schema_owner

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("app")]


@pytest.fixture
def triggers(db_session: Session) -> None:
    with schema_owner(db_session):
        install_foreign_target_triggers(db_session)
    with schema_owner(db_session):
        install_adoption_triggers(db_session)


def _build_main_projection(session: Session, project: Project) -> set[uuid.UUID]:
    with graph_layer_scope(GraphLayer.ALL):
        projection = materialize_network_graph_projection(
            session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            prewarm_binary_artifacts=False,
        )
        session.commit()
        loaded = load_network_graph_projection(
            session, project_id=project.id, tenant_id=project.tenant_id
        )
    assert loaded is not None and loaded.id == projection.id
    return _nodes(session, projection.id)


def _nodes(session: Session, projection_id: uuid.UUID) -> set[uuid.UUID]:
    return set(
        session.execute(
            text("SELECT entity_id FROM network_graph_projection_nodes WHERE projection_id = :id"),
            {"id": projection_id},
        ).scalars()
    )


def _commit_changes(
    session: Session, branch: ProjectBranch, *, resource_id: uuid.UUID | None = None
) -> None:
    """Stage and commit the branch's changes, or only those of ``resource_id``."""

    query = select(ProjectBranchChange).where(ProjectBranchChange.branch_id == branch.id)
    if resource_id is not None:
        query = query.where(ProjectBranchChange.resource_id == resource_id)
    changes = session.exec(query.execution_options(include_all_project_branches=True)).all()
    assert changes
    stage_changes(session, branch=branch, changes=list(changes), staged=True, actor_id=None)
    commit_staged_changes(session, branch=branch, actor_id=None, message="Branch work")
    session.commit()


def _labelled(session: Session, branch_id: uuid.UUID) -> set[uuid.UUID]:
    return set(
        session.execute(
            text("SELECT id FROM entities WHERE project_branch_id = :branch"),
            {"branch": branch_id},
        ).scalars()
    )


def test_main_projection_built_after_branch_work_rebuilds_after_the_merge(
    db_session: Session, project: Project, triggers: None
) -> None:
    """Nothing the merge changes is newer than Main's input watermark.

    The branch edits a Main entity (copy-on-write) and creates one; Main's map
    is built after that work, then the branch merges. The created row joins
    Main by membership and the working copy leaves for the residual branch,
    neither moving a clock, so a refresh seeded by "inputs changed since the
    last build" would see neither.
    """

    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Edits a Main entity",
        clock_at=datetime.now(timezone.utc),
    )
    fixture = LayeredMergeFixture(project, branch)
    main_row = fixture.add(db_session, "main_row", entity_row(fixture, "main_row"))
    db_session.commit()
    fixture.add(db_session, "branch", branch)
    db_session.commit()
    with selected_branch_scope(branch.id):
        copy = ensure_working_copy(
            db_session, main_row, resource_kind="entity", display_name="main_row"
        )
        copy.properties = {"tier": "gold"}
        db_session.add(copy)
        record_working_copy_change(
            db_session, copy, resource_kind="entity", display_name="main_row"
        )
        created = fixture.add(
            db_session,
            "created",
            entity_row(fixture, "branch_created", project_branch_id=branch.id),
        )
        copy_id, created_id = copy.id, created.id
        db_session.commit()
        _commit_changes(db_session, branch)
    with selected_branch_scope(None):
        before = _build_main_projection(db_session, project)
    assert main_row.id in before and copy_id not in before and created_id not in before

    report = run_merge(db_session, fixture)

    residual = uuid.UUID(str(report["layered"]["residual_branch_id"]))
    assert copy_id in _labelled(db_session, residual)
    with selected_branch_scope(None):
        after = _build_main_projection(db_session, project)
    assert copy_id not in after
    assert main_row.id in after
    assert created_id in after


def test_main_projection_after_merge_drops_evicted_copies_and_shows_main_rows(
    db_session: Session, project: Project, triggers: None
) -> None:
    fixture = build_layered_merge_fixture(db_session, project)
    by_label = {name: row_id for row_id, name in fixture.labels.items()}
    edit_main, edit_copy = by_label["edit"], by_label["edit@working_copy"]
    with selected_branch_scope(None):
        before = _build_main_projection(db_session, project)
    assert edit_main in before
    # The branch's own map, where its working copy stands in for the Main row,
    # is a branch resource the write guard ledgers; the branch commits it.
    with selected_branch_scope(fixture.branch.id), graph_layer_scope(GraphLayer.ALL):
        branch_projection = materialize_network_graph_projection(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            prewarm_binary_artifacts=False,
        ).id
        db_session.commit()
        _commit_changes(db_session, fixture.branch, resource_id=branch_projection)
    assert edit_copy in _nodes(db_session, branch_projection)

    report = run_layered_merge(db_session, fixture)

    residual = uuid.UUID(str(report["layered"]["residual_branch_id"]))
    evicted = _labelled(db_session, residual)
    assert edit_copy in evicted
    # The map reads freshness without recomputing the source digest; what Main
    # serves after the merge (its own map or the one the branch handed it)
    # must read stale there, or the map keeps serving the branch's working
    # copies and never asks for a rebuild.
    with selected_branch_scope(None), graph_layer_scope(GraphLayer.ALL):
        served, status, _signature = _projection_status(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            validate_freshness=False,
        )
    assert served is not None
    assert status == "stale"
    with selected_branch_scope(None):
        after = _build_main_projection(db_session, project)
    assert not after & evicted
    assert edit_main in after
