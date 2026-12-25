"""Narrow full-export time hulls match the canonical logical-edge relation."""

from datetime import UTC, datetime

import pytest
from sqlalchemy import text

from backend.core.network.projections import materialize_network_graph_projection
from backend.core.network.projections.binary.streaming_queries import (
    _EDGES_SQL,
    _EDGES_SQL_SOURCE,
)
from backend.core.network.projections.binary.streaming_stages import (
    full_read_stages,
    overview_read_stages,
)
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.ontology.logical_relationships import (
    SELECTED_EDGE_BOUNDS_RELATION,
    SELECTED_EDGES_RELATION,
    network_relationship_bounds_sql,
    network_relationships_sql,
)
from backend.models.project_branches import ProjectBranch, ProjectBranchChange
from backend.tests.integration.network.network_bundled_fixtures import _seed

pytestmark = pytest.mark.integration


def _assert_parity(session, projection):
    parameters = {"projection_id": projection.id}
    canonical = network_relationships_sql(
        projection_scope=True, selected_edges=True, indexed_selection=True
    )
    expected = session.execute(
        text(f"SELECT id, valid_from, valid_to FROM ({canonical}) rel ORDER BY id"), parameters
    ).all()
    actual = session.execute(
        text(network_relationship_bounds_sql() + " ORDER BY id"), parameters
    ).all()
    assert actual == expected
    exported = session.execute(_EDGES_SQL, parameters).mappings().all()
    hulls = {row.id: (row.valid_from, row.valid_to) for row in expected}
    assert {row["relationship_id"]: (row["valid_from"], row["valid_to"]) for row in exported} == {
        row["relationship_id"]: hulls.get(row["relationship_id"], (None, None)) for row in exported
    }
    return actual


@pytest.mark.parametrize("on_branch", [False, True])
@pytest.mark.parametrize("missing", ["neither", "from", "to", "both"])
def test_bounds_preserve_repeated_observation_hull_and_physical_supremacy(
    db_session, project, on_branch, missing
):
    branch = ProjectBranch(tenant_id=project.tenant_id, project_id=project.id, name="Bounds")
    db_session.add(branch)
    db_session.flush()
    branch_id = branch.id if on_branch else None
    _, _, _, overlap, physical, bundled_id = _seed(db_session, project, branch_id)
    with selected_branch_scope(branch_id):
        projection = materialize_network_graph_projection(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            prewarm_binary_artifacts=False,
        )
        # One repeated observation can make either bound unbounded independently;
        # the old physical row's 1990 bound must never leak into bundled evidence.
        for bound in ("from", "to"):
            if missing in (bound, "both"):
                db_session.execute(
                    text(
                        f"UPDATE tabular_relationship_bundles SET valid_{bound}_values[1]=NULL "
                        "WHERE project_id=:project AND row_key='source-1'"
                    ),
                    {"project": project.id},
                )
        with full_read_stages(db_session, projection.id):
            rows = _assert_parity(db_session, projection)
            plan = db_session.execute(
                text("EXPLAIN (FORMAT JSON) " + network_relationship_bounds_sql()),
                {"projection_id": projection.id},
            ).scalar_one()
        hulls = {row.id: (row.valid_from, row.valid_to) for row in rows}
        assert hulls[overlap.id] == (
            None if missing in ("from", "both") else datetime(2026, 1, 1, tzinfo=UTC),
            None if missing in ("to", "both") else datetime(2026, 3, 1, tzinfo=UTC),
        )
        assert hulls[physical.id] == (None, None)
        assert hulls[bundled_id][1] is None

        def nodes(node):
            yield node
            for child in node.get("Plans", []):
                yield from nodes(child)

        # This is the actual PostgreSQL plan, not a substring assertion on SQL.
        assert not {node["Node Type"] for node in nodes(plan[0]["Plan"])} & {"WindowAgg", "Unique"}


def test_edge_read_consumes_the_staged_hull_instead_of_aggregating_bundles(db_session, project):
    """The sorted edge read must not carry the hull aggregate in its own statement.

    Both halves are bounded by one per-statement cap. On a graph of
    millions of edges the combined statement can run into the cap and dead-letter
    the projection; staged apart each half stays well under it.
    """
    _seed(db_session, project, None)
    projection = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        prewarm_binary_artifacts=False,
    )
    with full_read_stages(db_session, projection.id):
        staged = db_session.execute(
            text(f"SELECT count(*) FROM pg_temp.{SELECTED_EDGE_BOUNDS_RELATION}")
        ).scalar_one()
        plan = db_session.execute(
            text("EXPLAIN (FORMAT JSON) " + _EDGES_SQL_SOURCE),
            {"projection_id": projection.id},
        ).scalar_one()

    def nodes(node):
        yield node
        for child in node.get("Plans", []):
            yield from nodes(child)

    assert staged > 0
    # The hull is one staged row per selected edge; the read only joins it.
    assert not {node["Node Type"] for node in nodes(plan[0]["Plan"])} & {
        "Aggregate",
        "GroupAggregate",
        "HashAggregate",
        "WindowAgg",
        "ProjectSet",
    }


def test_overview_stages_its_selection_and_hull_for_first_paint(db_session, project):
    """First paint reads a staged join, not a whole-projection statement.

    The overview ranks every projection node to number its edges and then
    attaches the bundled hull. Joined into one statement those overran the
    per-statement cap on a graph of millions of edges, so every overview artifact
    request failed and the pane spun on a fresh projection.
    """
    _, _, _, overlap, _, _ = _seed(db_session, project, None)
    projection = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        prewarm_binary_artifacts=False,
    )
    with overview_read_stages(db_session, projection.id, max_edges=100):
        staged_edges = db_session.execute(
            text(f"SELECT count(*) FROM pg_temp.{SELECTED_EDGES_RELATION}")
        ).scalar_one()
        staged_hull = db_session.execute(
            text(f"SELECT count(*) FROM pg_temp.{SELECTED_EDGE_BOUNDS_RELATION}")
        ).scalar_one()
        rows = db_session.execute(_EDGES_SQL, {"projection_id": projection.id}).mappings().all()
        plan = db_session.execute(
            text("EXPLAIN (FORMAT JSON) " + _EDGES_SQL_SOURCE),
            {"projection_id": projection.id},
        ).scalar_one()

    def nodes(node):
        yield node
        for child in node.get("Plans", []):
            yield from nodes(child)

    assert staged_edges > 0 and staged_hull > 0
    hulls = {row["relationship_id"]: (row["valid_from"], row["valid_to"]) for row in rows}
    # The bundled hull still reaches the artifact through the staged join.
    assert hulls[overlap.id] == (
        datetime(2026, 1, 1, tzinfo=UTC),
        datetime(2026, 3, 1, tzinfo=UTC),
    )
    assert not {node["Node Type"] for node in nodes(plan[0]["Plan"])} & {
        "Aggregate",
        "GroupAggregate",
        "HashAggregate",
        "WindowAgg",
        "ProjectSet",
    }


def test_overlay_hides_main_bundle_before_physical_supremacy(db_session, project):
    _, _, _, overlap, _, _ = _seed(db_session, project, None)
    branch = ProjectBranch(tenant_id=project.tenant_id, project_id=project.id, name="Overlay")
    db_session.add(branch)
    db_session.flush()
    with selected_branch_scope(branch.id):
        projection = materialize_network_graph_projection(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            prewarm_binary_artifacts=False,
        )
        db_session.add(
            ProjectBranchChange(
                tenant_id=project.tenant_id,
                project_id=project.id,
                branch_id=branch.id,
                resource_kind="relationship",
                resource_id=overlap.id,
                logical_resource_id=overlap.id,
                display_name="Replaced observation",
                change_type="updated",
            )
        )
        db_session.execute(
            text("UPDATE entity_relationships SET project_branch_id=:branch WHERE id=:id"),
            {"branch": branch.id, "id": overlap.id},
        )
        db_session.flush()
        with full_read_stages(db_session, projection.id):
            rows = _assert_parity(db_session, projection)
        assert next(row for row in rows if row.id == overlap.id).valid_from == datetime(
            1990, 1, 1, tzinfo=UTC
        )


@pytest.mark.parametrize("scope_change", ["tenant", "project", "missing_id"])
def test_bounds_do_not_attach_other_scope_or_missing_relationships(
    db_session, project, scope_change
):
    import uuid

    from backend.models.projects.projects import Project
    from backend.models.tenants.tenants import Tenant

    _seed(db_session, project, None)
    projection = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        prewarm_binary_artifacts=False,
    )
    # Scope moves before the export stages its inputs, exactly as a projection
    # belonging to another tenant or project would be read: the hull is staged
    # under the projection's own scope, so a mid-flight rescope is not a case
    # the production path can produce.
    if scope_change == "tenant":
        foreign = Tenant(name="Other bounds tenant", slug=f"bounds-{uuid.uuid4().hex}")
        db_session.add(foreign)
        db_session.flush()
        db_session.execute(
            text("UPDATE network_graph_projections SET tenant_id=:other WHERE id=:id"),
            {"other": foreign.id, "id": projection.id},
        )
    elif scope_change == "project":
        foreign_project = Project(
            tenant_id=project.tenant_id, name="Other bounds project", owner_id=project.owner_id
        )
        db_session.add(foreign_project)
        db_session.flush()
        db_session.execute(
            text("UPDATE network_graph_projections SET project_id=:other WHERE id=:id"),
            {"other": foreign_project.id, "id": projection.id},
        )
    with full_read_stages(db_session, projection.id):
        if scope_change == "missing_id":
            db_session.execute(
                text("UPDATE pg_temp.network_selected_edges SET relationship_id=gen_random_uuid()")
            )
        assert _assert_parity(db_session, projection) == []
        exported = db_session.execute(_EDGES_SQL, {"projection_id": projection.id}).all()
        # Another project's records are not shared with it, so none of its edges export.
        assert len(exported) == (0 if scope_change == "project" else 3)
        assert all(row.valid_from is None and row.valid_to is None for row in exported)
