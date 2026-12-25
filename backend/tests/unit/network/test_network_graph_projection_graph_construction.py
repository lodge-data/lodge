"""Network graph projection tests."""

# ruff: noqa: F403,F405

from __future__ import annotations

from backend.tests.unit.network.network_graph_projection_helpers import *  # noqa: F403


def test_asset_registered_with_project_partitions() -> None:
    ensure_asset_registrations()
    defn = get_asset(NETWORK_GRAPH_PROJECTION_ASSET_KEY)
    assert defn.key == NETWORK_GRAPH_PROJECTION_ASSET_KEY
    assert defn.group == "network"
    assert defn.partitions == NETWORK_GRAPH_PROJECTION_PARTITION_SPEC


def test_projection_includes_manual_assertions_and_excludes_proposals(
    db_session: Session,
    project: Project,
) -> None:
    source = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name="Operator-curated company",
    )
    asserted_target = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="facility",
        canonical_name="Operator-curated facility",
    )
    proposed_target = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="facility",
        canonical_name="Unreviewed facility",
    )
    db_session.add_all([source, asserted_target, proposed_target])
    db_session.flush()
    asserted = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=source.id,
        to_entity_id=asserted_target.id,
        relationship_type="operates",
        review_status="manual_asserted",
    )
    proposed = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=source.id,
        to_entity_id=proposed_target.id,
        relationship_type="operates",
        review_status="proposed",
    )
    db_session.add_all([asserted, proposed])
    db_session.commit()

    projection = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    relationship_ids = set(
        db_session.exec(
            select(NetworkGraphProjectionEdge.relationship_id).where(
                NetworkGraphProjectionEdge.projection_id == projection.id
            )
        ).all()
    )

    assert asserted.id in relationship_ids
    assert proposed.id not in relationship_ids


def test_large_graph_centrality_uses_bounded_seeded_betweenness(monkeypatch) -> None:
    graph = nx.path_graph(2_000, create_using=nx.DiGraph)
    observed: dict[str, object] = {}

    def _pagerank(probe: nx.DiGraph, *, max_iter: int) -> dict[int, float]:
        observed["pagerank_max_iter"] = max_iter
        return {node: 1.0 / probe.number_of_nodes() for node in probe.nodes()}

    def _betweenness(
        probe: nx.DiGraph,
        *,
        k: int | None = None,
        seed: int | None = None,
    ) -> dict[int, float]:
        observed["betweenness_k"] = k
        observed["betweenness_seed"] = seed
        return {node: 0.0 for node in probe.nodes()}

    monkeypatch.setattr(network_analysis.nx, "pagerank", _pagerank)
    monkeypatch.setattr(network_analysis.nx, "betweenness_centrality", _betweenness)

    centralities = network_analysis.compute_centralities(graph)

    assert len(centralities) == graph.number_of_nodes()
    assert observed["pagerank_max_iter"] == 100
    assert observed["betweenness_k"] == network_analysis._BETWEENNESS_SAMPLE_CAP
    assert observed["betweenness_seed"] == network_analysis._BETWEENNESS_SAMPLE_SEED


def test_project_graph_aggregates_parallel_relationships_before_networkx(
    db_session: Session,
    project: Project,
) -> None:
    source = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="author",
        canonical_name="Source Author",
    )
    target = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="publication",
        canonical_name="Target Publication",
    )
    db_session.add_all([source, target])
    db_session.flush()
    for index in range(50):
        db_session.add(
            EntityRelationship(
                tenant_id=project.tenant_id,
                project_id=project.id,
                from_entity_id=source.id,
                to_entity_id=target.id,
                relationship_type="authored",
                properties={"row": index},
            )
        )
    db_session.commit()

    graph, _entity_lookup = network_analysis.build_project_graph(db_session, project.id)

    assert graph.number_of_nodes() == 2
    assert graph.number_of_edges() == 1
    _source_id, _target_id, edge_data = next(iter(graph.edges(data=True)))
    assert edge_data["parallel_relationship_count"] == 50
    assert edge_data["evidence_count"] == 50


def test_project_graph_uses_sparse_revision_overrides(
    db_session: Session,
    project: Project,
) -> None:
    canonical = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="author",
        canonical_name="Canonical Author",
    )
    retired = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="author",
        canonical_name="Retired Author",
        archived_at=datetime.now(timezone.utc),
    )
    target = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="publication",
        canonical_name="Target Publication",
    )
    db_session.add_all([canonical, retired, target])
    db_session.flush()
    db_session.add(
        EntityRelationship(
            tenant_id=project.tenant_id,
            project_id=project.id,
            from_entity_id=retired.id,
            to_entity_id=target.id,
            relationship_type="authored",
            properties={},
        )
    )
    revision = EntityGraphRevision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=1,
        status=GRAPH_REVISION_ACTIVE,
        source_kind="test",
        metadata_json={"membership_mode": "canonical_overrides"},
    )
    db_session.add(revision)
    db_session.flush()
    db_session.add(
        EntityGraphRevisionMembership(
            tenant_id=project.tenant_id,
            project_id=project.id,
            revision_id=revision.id,
            canonical_entity_id=canonical.id,
            member_entity_id=retired.id,
            membership_status="merged",
        )
    )
    db_session.commit()

    graph, _entity_lookup = network_analysis.build_project_graph(
        db_session,
        project.id,
        entity_graph_revision_id=revision.id,
    )

    assert graph.number_of_nodes() == 2
    assert graph.has_edge(str(canonical.id), str(target.id))


def test_project_graph_caps_relationship_pairs_for_projection(
    db_session: Session,
    project: Project,
) -> None:
    hub = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="author",
        canonical_name="Hub Author",
    )
    targets = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="publication",
            canonical_name=f"Publication {index}",
        )
        for index in range(30)
    ]
    db_session.add(hub)
    db_session.add_all(targets)
    db_session.flush()
    for index, target in enumerate(targets):
        for _ in range(index + 1):
            db_session.add(
                EntityRelationship(
                    tenant_id=project.tenant_id,
                    project_id=project.id,
                    from_entity_id=hub.id,
                    to_entity_id=target.id,
                    relationship_type="authored",
                )
            )
    db_session.commit()

    graph, _entity_lookup = network_analysis.build_project_graph(
        db_session,
        project.id,
        edge_pair_cap=10,
        include_relationship_metadata=False,
    )

    assert graph.number_of_edges() == 10
    assert graph.graph["relationship_pair_count"] == 30
    assert graph.graph["relationship_pair_cap"] == 10
    assert graph.graph["relationship_pairs_truncated"] is True
    retained_counts = sorted(
        data["parallel_relationship_count"] for _source, _target, data in graph.edges(data=True)
    )
    assert retained_counts == list(range(21, 31))


def test_project_graph_filters_and_caps_nodes_for_projection(
    db_session: Session,
    project: Project,
) -> None:
    rows = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type=entity_type,
            canonical_name=name,
            mention_count=mention_count,
        )
        for entity_type, name, mention_count in (
            ("author", "Ada", 10),
            ("publication", "SELECT", 8),
            ("institution", "Lovelace Lab", 6),
            ("coauthorship_edge", "event row", 100),
            ("derived_evidence_record", "derived row", 100),
        )
    ]
    db_session.add_all(rows)
    db_session.commit()

    graph, _entity_lookup = network_analysis.build_project_graph(
        db_session,
        project.id,
        node_limit=2,
        exclude_entity_types={"coauthorship_edge"},
        exclude_entity_type_prefixes=("derived_",),
    )

    assert graph.number_of_nodes() == 2
    assert graph.graph["entity_count"] == 3
    assert graph.graph["entity_limit"] == 2
    assert graph.graph["entities_truncated"] is True
    labels = {data["label"] for _node, data in graph.nodes(data=True)}
    assert labels == {"Ada", "SELECT"}


def test_project_graph_node_cap_can_prefer_relationship_endpoints(
    db_session: Session,
    project: Project,
) -> None:
    isolated = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="derived_evidence_record",
            canonical_name=f"isolated {index}",
            mention_count=100,
        )
        for index in range(5)
    ]
    event = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="coauthorship_edge",
        canonical_name="coauthorship event",
        mention_count=1,
    )
    author = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="author",
        canonical_name="Ada",
        mention_count=1,
    )
    publication = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="publication",
        canonical_name="SELECT",
        mention_count=1,
    )
    db_session.add_all([*isolated, event, author, publication])
    db_session.flush()
    db_session.add_all(
        [
            EntityRelationship(
                tenant_id=project.tenant_id,
                project_id=project.id,
                from_entity_id=event.id,
                to_entity_id=author.id,
                relationship_type="coauthorship_source_author",
            ),
            EntityRelationship(
                tenant_id=project.tenant_id,
                project_id=project.id,
                from_entity_id=event.id,
                to_entity_id=publication.id,
                relationship_type="coauthorship_publication",
            ),
        ]
    )
    db_session.commit()

    graph, _entity_lookup = network_analysis.build_project_graph(
        db_session,
        project.id,
        entity_types=["author", "publication", "coauthorship_edge"],
        node_limit=3,
        include_relationship_metadata=False,
        prefer_relationship_nodes=True,
    )

    assert graph.number_of_nodes() == 3
    assert graph.number_of_edges() == 2
    labels = {data["label"] for _node, data in graph.nodes(data=True)}
    assert labels == {"Ada", "SELECT", "coauthorship event"}


def test_branch_resident_entities_project_under_branch_scope(
    db_session: Session,
    project: Project,
) -> None:
    """A branch is a real checkout: its rows must reach its projection.

    The stages used to select ``project_branch_id IS NULL`` only, so a
    project whose ontology lives on a branch rendered a permanently empty
    graph there. The overlay also stays one-way: Main's projection must not
    see branch rows.
    """
    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.models.project_branches import ProjectBranch

    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="wip",
    )
    main_entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name="Main-side company",
    )
    db_session.add_all([branch, main_entity])
    db_session.commit()

    with selected_branch_scope(branch.id):
        branch_source = Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=branch.id,
            entity_type="organization",
            canonical_name="Branch-side company",
        )
        branch_target = Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=branch.id,
            entity_type="facility",
            canonical_name="Branch-side facility",
        )
        db_session.add_all([branch_source, branch_target])
        db_session.flush()
        branch_source_id = branch_source.id
        branch_target_id = branch_target.id
        db_session.add(
            EntityRelationship(
                tenant_id=project.tenant_id,
                project_id=project.id,
                project_branch_id=branch.id,
                from_entity_id=branch_source_id,
                to_entity_id=branch_target_id,
                relationship_type="operates",
                review_status="manual_asserted",
            )
        )
        db_session.commit()
        branch_projection = materialize_network_graph_projection(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
        )
        # Capture scalars before any expiry: outside the checkout the ambient
        # overlay hides branch-stamped rows, including the projection row.
        branch_projection_id = branch_projection.id
        assert branch_projection.project_branch_id == branch.id
        branch_node_ids = set(
            db_session.exec(
                select(NetworkGraphProjectionNode.entity_id).where(
                    NetworkGraphProjectionNode.projection_id == branch_projection_id
                )
            ).all()
        )
        assert {main_entity.id, branch_source_id, branch_target_id} <= branch_node_ids
        branch_edges = db_session.exec(
            select(NetworkGraphProjectionEdge).where(
                NetworkGraphProjectionEdge.projection_id == branch_projection_id
            )
        ).all()
        assert {(e.from_entity_id, e.to_entity_id) for e in branch_edges} == {
            (branch_source_id, branch_target_id)
        }
        db_session.commit()
    project_id = project.id
    tenant_id = project.tenant_id
    main_entity_id = main_entity.id
    db_session.expunge_all()

    main_projection = materialize_network_graph_projection(
        db_session,
        project_id=project_id,
        tenant_id=tenant_id,
    )
    main_node_ids = set(
        db_session.exec(
            select(NetworkGraphProjectionNode.entity_id).where(
                NetworkGraphProjectionNode.projection_id == main_projection.id
            )
        ).all()
    )
    assert main_entity_id in main_node_ids
    assert branch_source_id not in main_node_ids
    assert branch_target_id not in main_node_ids
