"""Full exports pack only open records and omit unused label hydration."""

from __future__ import annotations

import json

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.network.projections.binary import streaming_queries as queries
from backend.core.network.projections.binary.read_authority import prepare_binary_read
from backend.core.network.projections.binary.streaming_stages import full_read_stages
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.projects.members import ProjectMember
from backend.modules.permissions.role_lookup import role_id_for_key
from backend.tests.support.acting_person import join_organization
from backend.tests.support.guest_access import (
    define_dimension,
    grant_principal,
    restrict_entity,
    restrict_record,
)
from backend.tests.unit.network.test_network_graph_binary_space_builders import _seed


@pytest.mark.parametrize("entitled", [False, True])
def test_full_readers_pack_only_open_records(
    db_session: Session, project, normal_user, admin_user, entitled: bool
):
    """A packed full read is shared by every caller, so it leaves out a restricted
    entity and its relationships even for a reader entitled to see them."""
    projection, _, _, entity = _seed(db_session, project)
    restricted_id = entity.id
    defined = define_dimension(db_session, project, "team", ["staff"])
    restrict_entity(db_session, defined, restricted_id, "staff")
    join_organization(db_session, normal_user, project.tenant_id)
    db_session.add(
        ProjectMember(
            project_id=project.id,
            user_id=normal_user.id,
            role_id=role_id_for_key(db_session, key="viewer", tenant_id=None),
            added_by=admin_user.id,
        )
    )
    db_session.commit()
    reader = AccessPrincipal("user", str(normal_user.id))
    if entitled:
        grant_principal(db_session, defined, reader, "staff")
    parameters = {"projection_id": projection.id}
    with tenant_scope(project.tenant_id), principal_scope(reader):
        assert db_session.execute(
            text("SELECT count(*) FROM entities WHERE id = :id"), {"id": restricted_id}
        ).scalar_one() == (1 if entitled else 0)
        prepare_binary_read(db_session, projection)
        for statement in (queries._NODES_SQL, text(queries._LABEL_NODES_SQL_SOURCE)):
            ids = {row.entity_id for row in db_session.execute(statement, parameters)}
            assert restricted_id not in ids
            assert len(ids) == 2
        with full_read_stages(db_session, projection.id):
            edges = db_session.execute(queries._EDGES_SQL, parameters).mappings().all()
        assert edges
        assert all(
            restricted_id not in (edge["from_entity_id"], edge["to_entity_id"]) for edge in edges
        )
        expected_communities = len(
            {row.community for row in db_session.execute(queries._NODES_SQL, parameters)}
        )
        assert queries.visible_community_count(db_session, projection.id) == expected_communities


@pytest.mark.usefixtures("acting_admin")
def test_full_edge_read_leaves_out_a_restricted_relationship_between_open_entities(
    db_session: Session, project
):
    projection, south, north, _ = _seed(db_session, project)
    relationship_id = db_session.execute(
        text(
            "SELECT id FROM entity_relationships WHERE from_entity_id = :south "
            "AND to_entity_id = :north"
        ),
        {"south": south.id, "north": north.id},
    ).scalar_one()
    defined = define_dimension(db_session, project, "team", ["staff"])
    restrict_record(db_session, defined, "entity_relationships", relationship_id, "staff")
    parameters = {"projection_id": projection.id}
    prepare_binary_read(db_session, projection)
    ids = {row.entity_id for row in db_session.execute(queries._NODES_SQL, parameters)}
    assert {south.id, north.id} <= ids
    with full_read_stages(db_session, projection.id):
        edges = db_session.execute(queries._EDGES_SQL, parameters).mappings().all()
    assert relationship_id not in {edge["relationship_id"] for edge in edges}
    assert len(edges) == 1


def test_unlabelled_node_read_does_not_join_profiles(db_session: Session, project):
    projection, _, _, _ = _seed(db_session, project)
    plan = db_session.execute(
        text("EXPLAIN (FORMAT JSON) " + queries._NODES_SQL_SOURCE), {"projection_id": projection.id}
    ).scalar_one()
    assert "entity_profiles" not in json.dumps(plan)
    columns = db_session.execute(queries._NODES_SQL, {"projection_id": projection.id}).keys()
    assert "canonical_name" not in columns
    assert "entity_profiles" in queries._LABEL_NODES_SQL_SOURCE


def test_label_writer_preserves_profile_display_name(db_session: Session, project, tmp_path):
    from backend.core.network.projections.binary.builders_full_variants import _write_labels
    from backend.models.knowledge.entity_profiles import EntityProfile

    projection, entity, _, _ = _seed(db_session, project)
    db_session.add(
        EntityProfile(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_id=entity.id,
            display_name="Preferred display name",
            source_fingerprint="profile-fixture",
        )
    )
    db_session.flush()
    _write_labels(db_session, projection, tmp_path, None)
    ids = json.loads((tmp_path / "node_ids").read_text())
    labels = json.loads((tmp_path / "node_labels").read_text())
    assert labels[ids.index(str(entity.id))] == "Preferred display name"


def test_branch_profile_overlay_does_not_duplicate_a_node(db_session: Session, project):
    """One node per entity when a branch overlays Main's profile.

    ``entity_profiles`` is branch-scoped and the branch select hook only
    rewrites ORM statements, so an unscoped raw join matched Main's row and the
    branch's and returned the node twice. A duplicate shifts every later node
    index away from the edge selection's numbering and inflates the packed node
    count past ``projection.node_count``, which is what ``matching.py``
    compares: the artifact is rejected the moment it is written, so the pane
    rebuilds it forever.
    """
    from backend.core.network.projections.binary.streaming_queries import (
        _LABEL_NODES_SQL_SOURCE,
    )
    from backend.core.network.projections.windows.loader_queries import (
        _full_projection_nodes_sql,
    )
    from backend.models.knowledge.entity_profiles import EntityProfile
    from backend.models.project_branches import ProjectBranch

    branch = ProjectBranch(tenant_id=project.tenant_id, project_id=project.id, name="Overlay")
    db_session.add(branch)
    db_session.flush()
    with selected_branch_scope(branch.id):
        projection, entity, _, _ = _seed(db_session, project)
        # Hold the identifiers, not the ORM rows: a branch row is invisible to
        # a refresh issued from Main's scope.
        entity_id = entity.id
        node_count = projection.node_count
        projection_id = projection.id

    def add_profile(display_name: str) -> None:
        # The write hook stamps the ambient branch, so each row is written from
        # the scope that owns it rather than by setting the column by hand.
        db_session.add(
            EntityProfile(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_id=entity_id,
                display_name=display_name,
                source_fingerprint=f"profile-{display_name}",
            )
        )
        db_session.flush()

    add_profile("Main name")
    with selected_branch_scope(branch.id):
        add_profile("Branch name")
        assert (
            db_session.execute(
                text("SELECT count(*) FROM entity_profiles WHERE entity_id = :id"),
                {"id": entity_id},
            ).scalar_one()
            == 2
        )
        parameters = {"projection_id": projection_id}
        for statement in (
            _full_projection_nodes_sql(),
            text(_LABEL_NODES_SQL_SOURCE),
        ):
            rows = db_session.execute(statement, parameters).mappings().all()
            ids = [row["entity_id"] for row in rows]
            assert len(ids) == len(set(ids)) == node_count
            # The branch sees its own label, not Main's and not both rows.
            assert [row["canonical_name"] for row in rows if row["entity_id"] == entity_id] == [
                "Branch name"
            ]


def test_indexed_bounds_preserve_legacy_id_after_projection_source_change(db_session, project):
    from datetime import UTC, datetime

    from backend.core.network.projections import materialize_network_graph_projection
    from backend.tests.integration.network.network_bundled_fixtures import _seed as seed_bundles

    _, _, other, overlap, _, _ = seed_bundles(db_session, project, None)
    projection = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        prewarm_binary_artifacts=False,
    )
    # A persisted projection can outlive source/end-point mutations; relationship
    # identity, not equality with its old source, governs observation bounds.
    db_session.execute(
        text(
            "DELETE FROM network_graph_projection_edges "
            "WHERE projection_id=:pid AND relationship_id<>:rid"
        ),
        {"pid": projection.id, "rid": overlap.id},
    )
    db_session.execute(
        text(
            "UPDATE network_graph_projection_edges SET from_entity_id=:source "
            "WHERE projection_id=:pid"
        ),
        {"source": other.id, "pid": projection.id},
    )
    with full_read_stages(db_session, projection.id):
        rows = (
            db_session.execute(queries._EDGES_SQL, {"projection_id": projection.id})
            .mappings()
            .all()
        )
    assert len(rows) == 1
    assert rows[0]["relationship_id"] == overlap.id
    assert rows[0]["valid_from"] == datetime(2026, 1, 1, tzinfo=UTC)
    assert rows[0]["valid_to"] == datetime(2026, 3, 1, tzinfo=UTC)


def test_stages_rollback_on_failure_and_can_be_reused(db_session, project):
    projection, _, _, _ = _seed(db_session, project)
    for fails in (True, False):
        try:
            with full_read_stages(db_session, projection.id):
                assert (
                    db_session.execute(
                        text("SELECT count(*) FROM pg_temp.network_selected_edges")
                    ).scalar_one()
                    == 2
                )
                if fails:
                    raise ValueError("interrupted consumer")
        except ValueError:
            assert fails
        assert (
            db_session.execute(
                text("SELECT to_regclass('pg_temp.network_selected_edges')")
            ).scalar_one()
            is None
        )
        assert (
            db_session.execute(
                text("SELECT to_regclass('pg_temp.lodge_binary_nodes')")
            ).scalar_one()
            is None
        )


def test_stage_cleanup_remains_possible_after_deadline(db_session, project, monkeypatch):
    from backend.modules.asset_graph.runtime import deadline as runtime

    projection, _, _, _ = _seed(db_session, project)
    deadline = runtime.GraphExecutionDeadline.from_now(30)
    with monkeypatch.context() as clock:
        with pytest.raises(runtime.GraphExecutionDeadlineExceeded):
            with runtime.graph_execution_scope(db_session, deadline):
                with full_read_stages(db_session, projection.id):
                    clock.setattr(runtime.time, "monotonic", lambda: deadline.expires_at + 1)
                    db_session.execute(text("SELECT 1"))
    assert (
        db_session.execute(text("SELECT to_regclass('pg_temp.lodge_binary_nodes')")).scalar_one()
        is None
    )
    assert (
        db_session.execute(
            text("SELECT to_regclass('pg_temp.network_selected_edges')")
        ).scalar_one()
        is None
    )


def test_cancelled_artifact_read_closes_cursor_and_removes_stages(db_session, project, monkeypatch):
    from backend.core.network.projections.binary import builders_full_streaming as builder
    from backend.modules.asset_graph.runtime.deadline import GraphExecutionCancelled

    projection, _, _, _ = _seed(db_session, project)
    monkeypatch.setattr(builder, "_CHUNK_SIZE", 1)

    def cancel(stage, **values):
        if stage == "binary_node_read" and values.get("items") == 1:
            raise GraphExecutionCancelled("operator cancelled")

    with pytest.raises(GraphExecutionCancelled, match="operator cancelled"):
        builder.build_network_graph_binary_artifact_stream(
            db_session, projection=projection, progress_callback=cancel
        )
    assert (
        db_session.execute(text("SELECT to_regclass('pg_temp.lodge_binary_nodes')")).scalar_one()
        is None
    )
    assert (
        db_session.execute(
            text("SELECT to_regclass('pg_temp.network_selected_edges')")
        ).scalar_one()
        is None
    )
    assert not db_session.execute(text("SELECT name FROM pg_cursors")).all()
