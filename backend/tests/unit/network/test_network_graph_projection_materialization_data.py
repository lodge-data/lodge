"""Network graph projection materialization data tests."""

# ruff: noqa: F403,F405

from __future__ import annotations

import backend.core.network.projections.materialization as projection_materialization
from backend.core.network.projections.sql import SqlProjectionStats
from backend.tests.unit.network.network_graph_projection_helpers import *  # noqa: F403


def test_existing_materialization_keeps_binary_metadata_during_row_refresh(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    existing_projection = NetworkGraphProjection(
        tenant_id=project.tenant_id,
        project_id=project.id,
        graph_signature="old-signature",
        layout_algorithm=NETWORK_GRAPH_LAYOUT_ALGORITHM,
        node_count=50_000,
        edge_count=200_000,
        metadata_json={
            "binary_render_windows": {
                "slim:50000:200000": {
                    "projection_id": "old-projection",
                    "sha256": "old-window",
                }
            },
            "binary_render_artifact_slim": {"sha256": "old-full"},
        },
    )
    db_session.add(existing_projection)
    db_session.commit()

    observed: dict[str, object] = {}

    def fake_materialize_rows(*_args, projection: NetworkGraphProjection, **_kwargs):
        observed["signature"] = projection.graph_signature
        observed["metadata_json"] = dict(projection.metadata_json or {})
        return SqlProjectionStats(
            node_count=0,
            edge_count=0,
            community_count=0,
            relationship_pair_count=0,
            stage_timings_sec={},
        )

    monkeypatch.setattr(
        projection_materialization,
        "materialize_projection_rows_sql",
        fake_materialize_rows,
    )
    monkeypatch.setattr(
        projection_materialization,
        "ensure_network_graph_binary_artifact",
        lambda *_args, **_kwargs: (b"", {"sha256": "new-full"}),
    )

    materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )

    assert observed["signature"] == "old-signature"
    assert "binary_render_windows" in observed["metadata_json"]
    assert "binary_render_artifact_slim" in observed["metadata_json"]


def test_materialization_reconciles_legacy_source_scoped_projection_metadata(
    db_session: Session,
    project: Project,
) -> None:
    _seed_graph(db_session, project)
    mapping_id = uuid.uuid4()
    legacy_projection = NetworkGraphProjection(
        tenant_id=project.tenant_id,
        project_id=project.id,
        graph_signature="legacy-source-scoped",
        layout_algorithm=NETWORK_GRAPH_LAYOUT_ALGORITHM,
        metadata_json={
            "source_mapping_id": str(mapping_id),
            "source_projection_run_id": str(uuid.uuid4()),
            "source_materialization_id": str(uuid.uuid4()),
        },
    )
    db_session.add(legacy_projection)
    db_session.commit()

    projection = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    db_session.commit()
    db_session.refresh(projection)

    assert projection.id == legacy_projection.id
    assert projection.metadata_json["active_entity_graph_revision_id"] is None
    assert projection.metadata_json["source_revision_manifest_id"] is None
    assert projection.metadata_json["relationship_pair_count"] == 1
    assert projection.metadata_json["entity_count"] == 2
    assert "projection_stage_timings_sec" in projection.metadata_json
    assert projection.node_count == 2
    assert projection.edge_count == 1


def test_materialization_includes_project_defined_entity_types(
    db_session: Session,
    project: Project,
) -> None:
    filing = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="court_filing",
        canonical_name="Transcript Designation Form 8276",
        mention_count=1,
    )
    case = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="court_case",
        canonical_name="In re Clean Diesel",
        mention_count=1,
    )
    relationship = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=filing.id,
        to_entity_id=case.id,
        relationship_type="filed_in",
        properties={},
    )
    db_session.add_all([filing, case, relationship])
    db_session.commit()

    projection = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    db_session.commit()

    node_rows = db_session.exec(
        select(NetworkGraphProjectionNode).where(
            col(NetworkGraphProjectionNode.projection_id) == projection.id
        )
    ).all()
    edge_rows = db_session.exec(
        select(NetworkGraphProjectionEdge).where(
            col(NetworkGraphProjectionEdge.projection_id) == projection.id
        )
    ).all()

    assert {row.entity_id for row in node_rows} == {filing.id, case.id}
    assert {row.relationship_id for row in edge_rows} == {relationship.id}


def test_materialization_binds_relationships_through_active_revision(
    db_session: Session,
    project: Project,
) -> None:
    canonical = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Ada",
        mention_count=10,
    )
    merged = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Ada duplicate",
        mention_count=1,
        archived_at=datetime.now(timezone.utc),
    )
    target = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name="Lovelace Lab",
        mention_count=2,
    )
    db_session.add_all([canonical, merged, target])
    db_session.flush()
    relationship = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=merged.id,
        to_entity_id=target.id,
        relationship_type="works_at",
        properties={},
    )
    revision = EntityGraphRevision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=1,
        status=GRAPH_REVISION_ACTIVE,
        source_kind="test",
        metadata_json={},
    )
    db_session.add_all([relationship, revision])
    db_session.flush()
    project.active_entity_graph_revision_id = revision.id
    db_session.add(project)
    db_session.add_all(
        [
            EntityGraphRevisionMembership(
                tenant_id=project.tenant_id,
                project_id=project.id,
                revision_id=revision.id,
                canonical_entity_id=canonical.id,
                member_entity_id=canonical.id,
                membership_status="active",
            ),
            EntityGraphRevisionMembership(
                tenant_id=project.tenant_id,
                project_id=project.id,
                revision_id=revision.id,
                canonical_entity_id=canonical.id,
                member_entity_id=merged.id,
                membership_status="merged",
            ),
            EntityGraphRevisionMembership(
                tenant_id=project.tenant_id,
                project_id=project.id,
                revision_id=revision.id,
                canonical_entity_id=target.id,
                member_entity_id=target.id,
                membership_status="active",
            ),
        ]
    )
    db_session.commit()

    projection = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    db_session.commit()

    node_rows = db_session.exec(
        select(NetworkGraphProjectionNode).where(
            col(NetworkGraphProjectionNode.projection_id) == projection.id
        )
    ).all()
    edge_row = db_session.exec(
        select(NetworkGraphProjectionEdge).where(
            col(NetworkGraphProjectionEdge.projection_id) == projection.id
        )
    ).one()
    assert {row.entity_id for row in node_rows} == {canonical.id, target.id}
    assert edge_row.relationship_id == relationship.id
    assert edge_row.from_entity_id == canonical.id
    assert edge_row.to_entity_id == target.id

    before_signature = projection_cache.network_graph_signature(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    relationship.properties = {"role": "updated"}
    relationship.updated_at = datetime.now(timezone.utc)
    db_session.add(relationship)
    db_session.commit()

    after_signature = projection_cache.network_graph_signature(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    assert after_signature != before_signature


def test_network_graph_signature_tracks_active_revision_pointer(
    db_session: Session,
    project: Project,
) -> None:
    revision = EntityGraphRevision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=1,
        status=GRAPH_REVISION_ACTIVE,
        source_kind="test",
        metadata_json={},
    )
    db_session.add(revision)
    db_session.commit()

    before = projection_cache.network_graph_signature(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    project.active_entity_graph_revision_id = revision.id
    db_session.add(project)
    db_session.commit()

    after = projection_cache.network_graph_signature(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )

    assert after != before


def test_materialization_excludes_archived_entities(
    db_session: Session,
    project: Project,
) -> None:
    live = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name="Robert Bosch LLC",
        mention_count=1,
    )
    archived = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name="Robert Bosch LLC",
        mention_count=0,
        archived_at=datetime.now(timezone.utc),
    )
    db_session.add_all([live, archived])
    db_session.commit()

    projection = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    db_session.commit()

    node_rows = db_session.exec(
        select(NetworkGraphProjectionNode).where(
            col(NetworkGraphProjectionNode.projection_id) == projection.id
        )
    ).all()
    assert {row.entity_id for row in node_rows} == {live.id}


def test_projected_window_filters_stale_archived_projection_rows(
    db_session: Session,
    project: Project,
) -> None:
    live = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name="Robert Bosch LLC",
        mention_count=1,
    )
    archived = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name="Robert Bosch LLC",
        mention_count=1,
        archived_at=datetime.now(timezone.utc),
    )
    db_session.add_all([live, archived])
    db_session.flush()
    rel = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=live.id,
        to_entity_id=archived.id,
        relationship_type="related_to",
        properties={},
    )
    db_session.add(rel)
    db_session.commit()

    projection = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    db_session.add(
        NetworkGraphProjectionNode(
            tenant_id=project.tenant_id,
            projection_id=projection.id,
            entity_id=archived.id,
            x=10,
            y=10,
            degree=1,
            pagerank=0.1,
            betweenness=0.0,
            community=0,
            lod_rank=0,
        )
    )
    db_session.add(
        NetworkGraphProjectionEdge(
            tenant_id=project.tenant_id,
            projection_id=projection.id,
            relationship_id=rel.id,
            from_entity_id=live.id,
            to_entity_id=archived.id,
            relationship_type="related_to",
            lod_rank=0,
            source_community=0,
            target_community=0,
            intra_community=True,
        )
    )
    db_session.commit()

    window = load_projected_graph_window(
        db_session,
        projection=projection,
        max_nodes=10,
        max_edges=10,
    )

    assert {node["id"] for node in window.nodes} == {str(live.id)}
    assert window.edges == []


def test_network_graph_signature_ignores_archived_entities(
    db_session: Session,
    project: Project,
) -> None:
    live = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name="Live",
        mention_count=1,
    )
    archived = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name="Archived",
        mention_count=1,
        archived_at=datetime.now(timezone.utc),
    )
    db_session.add_all([live, archived])
    db_session.commit()

    before = projection_cache.network_graph_signature(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    archived.canonical_name = "Archived renamed"
    archived.updated_at = datetime.now(timezone.utc)
    db_session.add(archived)
    db_session.commit()

    after = projection_cache.network_graph_signature(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )

    assert after == before
