"""Physical and compact relationship parity through persisted graph exports."""

from __future__ import annotations

import json
import math
import uuid
from contextlib import nullcontext
from datetime import UTC, datetime

import pytest
from sqlalchemy import text

from backend.core.network.projections import materialize_network_graph_projection
from backend.core.network.projections.binary.builders_aux_streaming import (
    build_network_graph_binary_ids_artifact_stream,
)
from backend.core.network.projections.binary.builders_full_streaming import (
    build_network_graph_binary_artifact_stream,
)
from backend.core.network.projections.export import export_graph_projection_snapshot
from backend.core.network.projections.windows.loader_lookups import _relationship_edge_fields_lookup
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.ontology.logical_relationships import network_relationships_sql
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.tabular_relationship_bundles import TabularRelationshipBundle
from backend.models.project_branches import ProjectBranch
from backend.tests.integration.network.network_bundled_fixtures import _arrays, _seed

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("on_branch", [False, True])
def test_full_projection_and_binary_include_deduplicated_bundles(db_session, project, on_branch):
    branch = None
    if on_branch:
        branch = ProjectBranch(
            tenant_id=project.tenant_id, project_id=project.id, name="Graph test"
        )
        db_session.add(branch)
        db_session.flush()
    branch_id = branch.id if branch else None
    source, target, other, overlap, physical, bundled_id = _seed(db_session, project, branch_id)
    with selected_branch_scope(branch_id):
        projection = materialize_network_graph_projection(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            prewarm_binary_artifacts=False,
        )
        assert projection.edge_count == 3
        snapshot = export_graph_projection_snapshot(db_session, projection=projection)
        assert {edge["relationship_id"] for edge in snapshot.edges} == {
            str(overlap.id),
            str(physical.id),
            str(bundled_id),
        }
        overlap_export = next(
            edge for edge in snapshot.edges if edge["relationship_id"] == str(overlap.id)
        )
        assert overlap_export["valid_from"] == "2026-01-01T00:00:00+00:00"
        assert overlap_export["valid_to"] == "2026-03-01T00:00:00+00:00"
        fields = _relationship_edge_fields_lookup(
            db_session,
            [overlap.id, bundled_id],
            project_id=project.id,
            tenant_id=project.tenant_id,
            project_branch_id=branch_id,
        )
        assert fields[bundled_id][2] is None
        from backend.core.network.projections.windows.loader_lookups import (
            _relationship_edge_metadata_lookup,
        )

        pending = set(db_session.new)
        metadata = _relationship_edge_metadata_lookup(
            db_session, [bundled_id], projection_id=projection.id
        )
        assert str(bundled_id) in metadata
        assert set(db_session.new) == pending

        streamed = build_network_graph_binary_artifact_stream(db_session, projection=projection)
        try:
            header, arrays = _arrays(streamed.read())
            assert header["node_count"] == 3 and header["edge_count"] == 3
            ids_artifact = build_network_graph_binary_ids_artifact_stream(
                db_session, projection=projection
            )
            try:
                ids_header, ids_arrays = _arrays(ids_artifact.read())
                assert ids_header["render_mode"] == "id_map"
                assert ids_header["total_edge_count"] == 3 and ids_header["edge_count"] == 0
                assert ids_arrays["node_uuid"] == arrays["node_uuid"]
            finally:
                ids_artifact.cleanup()
            ids = bytes(arrays["node_uuid"])
            node_ids = [str(uuid.UUID(bytes=ids[i : i + 16])) for i in range(0, len(ids), 16)]
            assert len(set(node_ids)) == 3
            for index, edge in enumerate(snapshot.edges):
                assert node_ids[arrays["edge_source_index"][index]] == edge["from_entity_id"]
                assert node_ids[arrays["edge_target_index"][index]] == edge["to_entity_id"]
                assert (
                    header["relationship_types"][arrays["edge_relationship_type_code"][index]]
                    == edge["relationship_type"]
                )
                assert arrays["edge_evidence_class"][index] == 1
                for bound in ("valid_from", "valid_to"):
                    actual = arrays[f"edge_{bound}"][index]
                    if edge[bound] is None:
                        assert math.isnan(actual)
                    else:
                        assert actual == datetime.fromisoformat(edge[bound]).timestamp()
        finally:
            streamed.cleanup()
        rows = db_session.execute(
            text(network_relationships_sql()),
            {
                "project_id": project.id,
                "tenant_id": project.tenant_id,
                "current_project_branch_id": branch_id,
            },
        ).all()
        assert len(rows) == 3


def test_duplicate_source_removal_invalidates_signature_and_repairs_bounds(db_session, project):
    from sqlalchemy import delete

    from backend.core.network.projections.signature import network_graph_signature

    source, target, other, overlap, physical, bundled_id = _seed(db_session, project, None)
    projection = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        prewarm_binary_artifacts=False,
    )
    db_session.commit()
    before = network_graph_signature(db_session, project_id=project.id, tenant_id=project.tenant_id)
    db_session.execute(
        delete(TabularRelationshipBundle).where(TabularRelationshipBundle.row_key == "source-0")
    )
    db_session.commit()
    after = network_graph_signature(db_session, project_id=project.id, tenant_id=project.tenant_id)
    assert before != after
    refreshed = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        prewarm_binary_artifacts=False,
    )
    assert refreshed.id == projection.id and refreshed.edge_count == 3
    exported = export_graph_projection_snapshot(db_session, projection=refreshed)
    assert (
        next(row for row in exported.edges if row["relationship_id"] == str(overlap.id))[
            "valid_from"
        ]
        == "2026-02-01T00:00:00+00:00"
    )
    db_session.execute(delete(TabularRelationshipBundle))
    db_session.commit()
    refreshed = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        prewarm_binary_artifacts=False,
    )
    assert refreshed.edge_count == 2
    assert str(bundled_id) not in {
        row["relationship_id"]
        for row in export_graph_projection_snapshot(db_session, projection=refreshed).edges
    }


def test_bundle_overlap_preserves_physical_review_governance(db_session, project):
    source, target, other, overlap, physical, bundled_id = _seed(db_session, project, None)
    overlap.review_status = "rejected"
    overlap.confidence = 0.7
    overlap.properties = {"provenance": {"reviewer": "governance desk"}}
    db_session.add(overlap)
    db_session.commit()
    rows = (
        db_session.execute(
            text(network_relationships_sql()),
            {
                "project_id": project.id,
                "tenant_id": project.tenant_id,
                "current_project_branch_id": None,
            },
        )
        .mappings()
        .all()
    )
    observed = next(row for row in rows if row["id"] == overlap.id)
    assert observed["review_status"] == "rejected" and observed["confidence"] == 0.7
    assert observed["properties"]["provenance"] == overlap.properties["provenance"]
    projection = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        prewarm_binary_artifacts=False,
    )
    assert projection.edge_count == 2
    assert str(overlap.id) not in {
        row["relationship_id"]
        for row in export_graph_projection_snapshot(db_session, projection=projection).edges
    }


def test_bundle_edges_follow_canonical_revision_endpoints(db_session, project):
    from backend.models.knowledge.identity_resolution import (
        EntityGraphRevision,
        EntityGraphRevisionMembership,
    )

    source, target, other, overlap, physical, bundled_id = _seed(db_session, project, None)
    canonical = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Canonical source",
    )
    revision = EntityGraphRevision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=1,
        status="active",
        source_kind="test",
        metadata_json={},
    )
    db_session.add_all([canonical, revision])
    db_session.flush()
    project.active_entity_graph_revision_id = revision.id
    db_session.add(project)
    db_session.add(
        EntityGraphRevisionMembership(
            tenant_id=project.tenant_id,
            project_id=project.id,
            revision_id=revision.id,
            canonical_entity_id=canonical.id,
            member_entity_id=source.id,
            membership_status="merged",
        )
    )
    db_session.commit()
    projection = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        prewarm_binary_artifacts=False,
    )
    exported = export_graph_projection_snapshot(db_session, projection=projection)
    assert {row["entity_id"] for row in exported.nodes} == {
        str(canonical.id),
        str(target.id),
        str(other.id),
    }
    assert len(exported.edges) == 3
    assert all(
        row["from_entity_id"] == str(canonical.id)
        for row in exported.edges
        if row["relationship_id"] in {str(overlap.id), str(bundled_id)}
    )


def test_foreign_bundle_cannot_suppress_or_change_local_physical_edge(db_session, project):
    from sqlalchemy import update

    from backend.models.projects.projects import Project

    source, target, other, overlap, physical, bundled_id = _seed(db_session, project, None)
    foreign = Project(tenant_id=project.tenant_id, name="Foreign graph", owner_id=project.owner_id)
    db_session.add(foreign)
    db_session.flush()
    _seed(db_session, foreign, None)
    db_session.execute(
        update(TabularRelationshipBundle)
        .where(TabularRelationshipBundle.project_id == foreign.id)
        .values(relationship_ids=[physical.id, physical.id])
    )
    db_session.commit()
    local = (
        db_session.execute(
            text(network_relationships_sql()),
            {
                "project_id": project.id,
                "tenant_id": project.tenant_id,
                "current_project_branch_id": None,
            },
        )
        .mappings()
        .all()
    )
    row = next(row for row in local if row["id"] == physical.id)
    assert row["relationship_type"] == "knows"
    assert row["from_entity_id"] == target.id and row["to_entity_id"] == other.id
    assert len(local) == 3
    wrong_tenant = db_session.execute(
        text(network_relationships_sql()),
        {
            "project_id": project.id,
            "tenant_id": uuid.uuid4(),
            "current_project_branch_id": None,
        },
    ).all()
    assert wrong_tenant == []
    columns = (
        "relationship_ids",
        "target_entity_ids",
        "evidence_ids",
        "mapping_ordinals",
        "valid_from_values",
        "valid_to_values",
    )
    assignments = ",".join(f"{column}=array_fill({column}[1],ARRAY[5000])" for column in columns)
    db_session.execute(
        text(f"UPDATE tabular_relationship_bundles SET {assignments} WHERE project_id=:id"),
        {"id": foreign.id},
    )
    plan = db_session.execute(
        text("EXPLAIN (ANALYZE,FORMAT JSON) " + network_relationships_sql()),
        {
            "project_id": project.id,
            "tenant_id": project.tenant_id,
            "current_project_branch_id": None,
        },
    ).scalar_one()[0]["Plan"]

    def function_rows(node):
        own = (
            node.get("Actual Rows", 0) * node.get("Actual Loops", 0)
            if node["Node Type"] == "Function Scan"
            else 0
        )
        return own + sum(function_rows(child) for child in node.get("Plans", []))

    assert function_rows(plan) == 4  # The 10,000 foreign observations were never expanded.


def test_source_contract_change_invalidates_cached_projection(db_session, project, monkeypatch):
    import backend.core.network.projections.access_freshness as signatures

    _seed(db_session, project, None)
    original = signatures.NETWORK_RELATIONSHIP_CONTRACT
    monkeypatch.setattr(signatures, "NETWORK_RELATIONSHIP_CONTRACT", "physical-only")
    projection = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        prewarm_binary_artifacts=False,
    )
    db_session.commit()
    old_signature = projection.graph_signature
    monkeypatch.setattr(signatures, "NETWORK_RELATIONSHIP_CONTRACT", original)
    refreshed = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        prewarm_binary_artifacts=False,
    )
    assert refreshed.id == projection.id and refreshed.graph_signature != old_signature
    assert refreshed.edge_count == 3


def test_bounded_edge_lookup_has_scoped_bundle_and_source_index_paths(
    db_session, project, tmp_path
):
    source, target, other, overlap, physical, bundled_id = _seed(db_session, project, None)
    db_session.execute(text("SET LOCAL enable_seqscan=off"))
    plan = db_session.execute(
        text("EXPLAIN (FORMAT JSON) " + network_relationships_sql(bounded_ids=True)),
        {
            "project_id": project.id,
            "tenant_id": project.tenant_id,
            "current_project_branch_id": None,
            "relationship_ids": [bundled_id],
        },
    ).scalar_one()
    serialized = json.dumps(plan, default=str)
    (tmp_path / "logical-edge-plan.json").write_text(serialized)
    assert "ix_entity_tabular_contrib" in serialized
    assert "source_entity_id" in serialized and "mapping_id" in serialized
    assert "Index Cond" in serialized
    # Bundles are bounded by the owner-side GIN probe (containment cannot drive
    # the index under row-level security).
    assert "lodge_bundles_holding_relationships" in serialized


@pytest.mark.parametrize("reader", ["window", "geo", "full", "overview", "full_stream"])
def test_small_edge_reads_do_not_expand_unrelated_same_project_bundles(db_session, project, reader):
    from backend.core.network.projections.binary.queries import (
        _geo_projection_incident_edges_sql,
        _ranked_projection_window_edges_sql,
    )
    from backend.core.network.projections.binary.streaming_queries import _EDGES_SQL_SOURCE
    from backend.core.network.projections.windows.loader_queries import _full_projection_edges_sql
    from backend.core.ontology.logical_relationships import network_relationship_bounds_sql

    source, target, other, overlap, _, _ = _seed(db_session, project, None)
    projection = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        prewarm_binary_artifacts=False,
    )
    extra_source, *_ = _seed(db_session, project, None)
    columns = (
        "relationship_ids",
        "target_entity_ids",
        "evidence_ids",
        "mapping_ordinals",
        "valid_from_values",
        "valid_to_values",
    )
    assignments = ",".join(f"{column}=array_fill({column}[1],ARRAY[5000])" for column in columns)
    db_session.execute(
        text(f"UPDATE tabular_relationship_bundles SET {assignments} WHERE source_entity_id=:id"),
        {"id": extra_source.id},
    )
    db_session.execute(
        text(
            "UPDATE network_graph_projection_edges SET lod_rank="
            "CASE WHEN relationship_id=:id THEN 0 ELSE 1 END "
            "WHERE projection_id=:projection"
        ),
        {"id": overlap.id, "projection": projection.id},
    )
    statement = {
        "window": _ranked_projection_window_edges_sql(),
        "geo": _geo_projection_incident_edges_sql(),
        "full": _full_projection_edges_sql(),
        # Both binary artifacts stage their selection and hull, then read the
        # same staged join; the full one streams every edge rather than one.
        # Neither may expand foreign bundles.
        "overview": text(_EDGES_SQL_SOURCE),
        "full_stream": text(_EDGES_SQL_SOURCE),
    }[reader]
    params = {
        "projection_id": projection.id,
        "max_edges": 1,
        "selected_node_ids": [source.id, target.id, other.id],
    }
    from backend.core.network.projections.binary.streaming_stages import (
        full_read_stages,
        overview_read_stages,
    )

    if reader == "full_stream":
        stages = full_read_stages(db_session, projection.id)
    elif reader == "overview":
        stages = overview_read_stages(db_session, projection.id, max_edges=1)
    else:
        stages = nullcontext()
    with stages:
        rows = db_session.execute(statement, params).all()
        if reader != "full_stream":
            assert len(rows) == 1
        row = rows[0]
        assert row.relationship_id == overlap.id
        assert row.valid_from == datetime(2026, 1, 1, tzinfo=UTC)
        # The full artifact stages its temporal hull ahead of the sorted read,
        # so bundle expansion happens in the staging statement now. That is the
        # statement this reader must hold to the same bound.
        expanded = (
            text(network_relationship_bounds_sql())
            if reader in ("full_stream", "overview")
            else statement
        )
        plan = db_session.execute(
            text("EXPLAIN (ANALYZE,FORMAT JSON) " + str(expanded)), params
        ).scalar_one()[0]["Plan"]

        def expanded_observations(node):
            own = (
                node.get("Actual Rows", 0) * node.get("Actual Loops", 0)
                if node["Node Type"] == "Function Scan" and node.get("Alias") == "observation"
                else 0
            )
            return own + sum(expanded_observations(child) for child in node.get("Plans", []))

        assert 0 < expanded_observations(plan) <= 4


def test_structural_signature_does_not_read_contribution_history(db_session, project):
    from sqlalchemy import event

    import backend.core.network.projections.signature as signatures

    _seed(db_session, project, None)
    statements = []

    def capture(_connection, _cursor, statement, _parameters, _context, _many):
        statements.append(statement)

    event.listen(db_session.bind, "before_cursor_execute", capture)
    try:
        actual = signatures.network_graph_structural_signature(
            db_session, project_id=project.id, tenant_id=project.tenant_id
        )
    finally:
        event.remove(db_session.bind, "before_cursor_execute", capture)
    assert not any(
        "ontology_entity_contributions" in sql
        or "entity_document_contributions" in sql
        or "ontology_relationship_evidence" in sql
        for sql in statements
    )
    assert statements
    db_session.execute(
        text("UPDATE entity_tabular_contributions SET updated_at='2040-01-01' WHERE project_id=:p"),
        {"p": project.id},
    )
    assert (
        signatures.network_graph_structural_signature(
            db_session, project_id=project.id, tenant_id=project.tenant_id
        )
        == actual
    )
