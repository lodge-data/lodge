"""Read-only transaction coverage for ontology path audits."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlmodel import Session

from backend.models.access.users import User
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.identity_resolution import (
    EntityGraphRevision,
    EntityGraphRevisionMembership,
)
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.workspaces.network_graph_projections import (
    NetworkGraphProjection,
    NetworkGraphProjectionEdge,
    NetworkGraphProjectionNode,
)
from backend.modules.ontology.e2e_path_audit import collect_ontology_e2e_path_audit
from backend.modules.ontology.e2e_path_audit.projection.network import (
    network_projection_edge_integrity_payload,
    network_projection_node_coverage_payload,
)


def test_e2e_path_audit_read_only_handles_revision_signature_cte(db_session: Session) -> None:
    project_id = uuid.uuid4()
    owner_id = uuid.uuid4()
    with Session(
        bind=db_session.connection(), join_transaction_mode="create_savepoint"
    ) as setup_session:
        project = _project(setup_session, project_id=project_id, owner_id=owner_id)
        revision = _active_revision(setup_session, project)
        revision_id = revision.id
        canonical_author = _entity(
            setup_session,
            project,
            entity_type="author",
            name="Canonical Author",
        )
        duplicate_author = _entity(
            setup_session,
            project,
            entity_type="author",
            name="Duplicate Author",
        )
        publication = _entity(
            setup_session,
            project,
            entity_type="publication",
            name="Readonly Signature Paper",
        )
        setup_session.add(
            EntityGraphRevisionMembership(
                project_id=project.id,
                revision_id=revision.id,
                canonical_entity_id=canonical_author.id,
                member_entity_id=duplicate_author.id,
            )
        )
        _relationship_type(
            setup_session,
            project,
            name="authored",
            from_type="author",
            to_type="publication",
        )
        _relationship(
            setup_session,
            project,
            from_entity=duplicate_author,
            to_entity=publication,
            relationship_type="authored",
        )
        setup_session.commit()

    with Session(
        bind=db_session.connection(), join_transaction_mode="create_savepoint"
    ) as audit_session:
        payload = collect_ontology_e2e_path_audit(
            audit_session,
            project_id=project_id,
            read_only=True,
        )

    assert payload["relationships"]["integrity"]["endpoint_type_mismatch_edges"] == 0
    assert payload["summary"]["network_projection"]["active_entity_graph_revision_id"] == str(
        revision_id
    )
    assert payload["network_projection"]["active_entity_graph_revision_id"] == str(revision_id)
    assert payload["network_projection"]["projection_active_entity_graph_revision_id"] is None
    assert payload["network_projection"]["source_revision_manifest_id"] is None
    assert payload["network_projection"]["projection_relationship_count"] == 1
    assert set(payload["network_projection"]["stage_timings_sec"]) >= {
        "load_projection",
        "signature",
        "relationship_signature_state",
        "node_coverage",
        "node_integrity",
        "edge_integrity",
    }
    assert all(value >= 0 for value in payload["network_projection"]["stage_timings_sec"].values())
    assert payload["network_projection"]["node_coverage"]["totals"]["eligible_entities"] == 3


def test_e2e_path_audit_project_payload_uses_validated_active_revision(
    db_session: Session,
) -> None:
    project_id = uuid.uuid4()
    owner_id = uuid.uuid4()
    with Session(
        bind=db_session.connection(), join_transaction_mode="create_savepoint"
    ) as setup_session:
        project = _project(setup_session, project_id=project_id, owner_id=owner_id)
        stale_revision_id = uuid.uuid4()
        stale_revision = EntityGraphRevision(
            id=stale_revision_id,
            project_id=project.id,
            revision_number=1,
            status="inactive",
            source_kind="test",
        )
        project.active_entity_graph_revision_id = stale_revision.id
        setup_session.add(project)
        setup_session.add(stale_revision)
        setup_session.commit()

    with Session(
        bind=db_session.connection(), join_transaction_mode="create_savepoint"
    ) as audit_session:
        payload = collect_ontology_e2e_path_audit(
            audit_session,
            project_id=project_id,
            read_only=True,
        )

    assert payload["project"]["active_entity_graph_revision_id"] is None
    assert payload["project"]["project_active_entity_graph_revision_id"] == str(stale_revision_id)
    assert {
        "severity": "error",
        "code": "missing_active_entity_graph_revision",
        "message": "Project has no active entity graph revision.",
        "project_pointer": str(stale_revision_id),
    } in payload["findings"]


def test_network_projection_node_coverage_reports_policy_exclusions(
    db_session: Session,
) -> None:
    project_id = uuid.uuid4()
    owner_id = uuid.uuid4()
    with Session(
        bind=db_session.connection(), join_transaction_mode="create_savepoint"
    ) as setup_session:
        project = _project(setup_session, project_id=project_id, owner_id=owner_id)
        projected_author = _entity(
            setup_session,
            project,
            entity_type="author",
            name="Projected Author",
        )
        _entity(
            setup_session,
            project,
            entity_type="author",
            name="Missing Author",
        )
        projected_derived = _entity(
            setup_session,
            project,
            entity_type="derived_trial_evidence_record",
            name="Projected Derived Evidence",
        )
        projection = NetworkGraphProjection(
            id=uuid.uuid4(),
            project_id=project.id,
            graph_signature="test",
            layout_algorithm="test",
        )
        projection_id = projection.id
        setup_session.add(projection)
        setup_session.flush()
        setup_session.add(
            NetworkGraphProjectionNode(
                id=uuid.uuid4(),
                projection_id=projection.id,
                entity_id=projected_author.id,
                x=0,
                y=0,
                lod_rank=0,
            )
        )
        setup_session.add(
            NetworkGraphProjectionNode(
                id=uuid.uuid4(),
                projection_id=projection.id,
                entity_id=projected_derived.id,
                x=1,
                y=1,
                lod_rank=1,
            )
        )
        setup_session.commit()

    with Session(
        bind=db_session.connection(), join_transaction_mode="create_savepoint"
    ) as audit_session:
        project = audit_session.get(Project, project_id)
        assert project is not None
        payload = network_projection_node_coverage_payload(
            audit_session,
            project,
            projection_id=projection_id,
            limit=10,
        )

    assert payload["policy"]["excluded_entity_type_prefixes"] == ["derived_"]
    assert payload["totals"] == {
        "active_entities": 3,
        "eligible_entities": 2,
        "excluded_entities": 1,
        "projected_nodes": 2,
        "projected_eligible_nodes": 1,
        "projected_excluded_nodes": 1,
        "missing_eligible_nodes": 1,
    }
    by_type = {row["entity_type"]: row for row in payload["by_type"]}
    assert by_type["author"]["missing_eligible_nodes"] == 1
    assert by_type["derived_trial_evidence_record"]["excluded_entities"] == 1
    assert by_type["derived_trial_evidence_record"]["projected_excluded_nodes"] == 1


def test_e2e_path_audit_reports_latest_blocked_projection_scopes(
    db_session: Session,
) -> None:
    project_id = uuid.uuid4()
    owner_id = uuid.uuid4()
    superseded_asset_id = uuid.uuid4()
    blocked_asset_id = uuid.uuid4()
    archived_asset_id = uuid.uuid4()
    with Session(
        bind=db_session.connection(), join_transaction_mode="create_savepoint"
    ) as setup_session:
        project = _project(setup_session, project_id=project_id, owner_id=owner_id)
        setup_session.add_all(
            [
                _data_table(project, table_id=blocked_asset_id, name="current_blocked"),
                _data_table(
                    project,
                    table_id=archived_asset_id,
                    name="archived_blocked",
                    archived=True,
                ),
                _projection_run(
                    project,
                    source_asset_id=superseded_asset_id,
                    status="blocked",
                    failure_summary="Ontology contract incomplete",
                    metadata_json={"contract_blockers": ["old blocker"]},
                ),
                _projection_run(
                    project,
                    source_asset_id=superseded_asset_id,
                    status="completed",
                    failure_summary=None,
                ),
                _projection_run(
                    project,
                    source_asset_id=blocked_asset_id,
                    status="blocked",
                    failure_summary="Ontology contract incomplete",
                    metadata_json={"contract_blockers": ["missing contract"]},
                ),
                _projection_run(
                    project,
                    source_asset_id=archived_asset_id,
                    status="blocked",
                    failure_summary="Ontology contract incomplete",
                    metadata_json={"contract_blockers": ["archived source"]},
                ),
            ]
        )
        setup_session.commit()

    with Session(
        bind=db_session.connection(), join_transaction_mode="create_savepoint"
    ) as audit_session:
        payload = collect_ontology_e2e_path_audit(
            audit_session,
            project_id=project_id,
            read_only=True,
            limit=5,
        )

    blocked = payload["materialization"]["latest_blocked_projection_scopes"]
    assert blocked["summary"]["latest_blocked_write_scopes"] == 2
    assert blocked["summary"]["latest_blocked_source_assets"] == 2
    assert blocked["summary"]["active_source_blocked_write_scopes"] == 1
    assert blocked["summary"]["active_source_blocked_assets"] == 1
    assert blocked["by_failure"] == [
        {
            "projector_key": "ontology_contract",
            "failure_summary": "Ontology contract incomplete",
            "write_scopes": 2,
            "source_assets": 2,
            "latest_created_at": blocked["by_failure"][0]["latest_created_at"],
        }
    ]
    lifecycle_rows = {row["source_lifecycle_status"]: row for row in blocked["by_source_lifecycle"]}
    assert lifecycle_rows["source_active"]["write_scopes"] == 1
    assert lifecycle_rows["source_archived"]["write_scopes"] == 1
    samples_by_asset = {row["source_asset_id"]: row for row in blocked["samples"]}
    active_sample = samples_by_asset[str(blocked_asset_id)]
    assert active_sample["source_lifecycle_status"] == "source_active"
    assert active_sample["contract_blockers"] == ["missing contract"]
    assert any(
        finding["code"] == "latest_projection_scopes_blocked"
        and finding["severity"] == "warning"
        and finding["blocked_write_scopes"] == 2
        and finding["active_source_blocked_write_scopes"] == 1
        for finding in payload["findings"]
    )


def test_network_projection_edge_integrity_reports_invalid_projected_endpoints(
    db_session: Session,
) -> None:
    project_id = uuid.uuid4()
    owner_id = uuid.uuid4()
    with Session(
        bind=db_session.connection(), join_transaction_mode="create_savepoint"
    ) as setup_session:
        project = _project(setup_session, project_id=project_id, owner_id=owner_id)
        source = _entity(setup_session, project, entity_type="author", name="Source")
        target = _entity(setup_session, project, entity_type="publication", name="Target")
        archived = _entity(
            setup_session,
            project,
            entity_type="author",
            name="Archived Source",
            archived=True,
        )
        excluded = _entity(
            setup_session,
            project,
            entity_type="derived_trial_evidence_record",
            name="Excluded Evidence",
        )
        projection = NetworkGraphProjection(
            id=uuid.uuid4(),
            project_id=project.id,
            graph_signature="test",
            layout_algorithm="test",
        )
        projection_id = projection.id
        setup_session.add(projection)
        setup_session.flush()
        for index, entity in enumerate((source, target, archived, excluded)):
            setup_session.add(
                NetworkGraphProjectionNode(
                    id=uuid.uuid4(),
                    projection_id=projection.id,
                    entity_id=entity.id,
                    x=float(index),
                    y=0,
                    lod_rank=index,
                )
            )
        setup_session.add_all(
            [
                _projection_edge(setup_session, projection, source, target, index=1),
                _projection_edge(setup_session, projection, source, source, index=2),
                _projection_edge(setup_session, projection, archived, target, index=3),
                _projection_edge(setup_session, projection, source, excluded, index=4),
            ]
        )
        setup_session.commit()

    with Session(
        bind=db_session.connection(), join_transaction_mode="create_savepoint"
    ) as audit_session:
        project = audit_session.get(Project, project_id)
        assert project is not None
        payload = network_projection_edge_integrity_payload(
            audit_session,
            project,
            projection_id=projection_id,
        )

    assert payload == {
        "projected_edges": 4,
        "self_loop_edges": 1,
        "missing_source_node_edges": 0,
        "missing_target_node_edges": 0,
        "missing_endpoint_edges": 0,
        "archived_endpoint_edges": 1,
        "cross_scope_endpoint_edges": 0,
        "policy_excluded_endpoint_edges": 1,
    }


def _project(session: Session, *, project_id: uuid.UUID, owner_id: uuid.UUID) -> Project:
    user = User(
        id=owner_id,
        email=f"ontology-readonly-{owner_id}@example.test",
        display_name="Ontology Readonly",
        is_admin=True,
    )
    project = Project(
        id=project_id,
        name="Read-only ontology audit",
        owner_id=user.id,
    )
    session.add(user)
    session.flush()
    session.add(project)
    session.flush()
    return project


def _active_revision(session: Session, project: Project) -> EntityGraphRevision:
    revision = EntityGraphRevision(
        id=uuid.uuid4(),
        project_id=project.id,
        revision_number=1,
        status="active",
        source_kind="test",
    )
    project.active_entity_graph_revision_id = revision.id
    session.add(project)
    session.add(revision)
    session.flush()
    return revision


def _entity(
    session: Session,
    project: Project,
    *,
    entity_type: str,
    name: str,
    archived: bool = False,
) -> Entity:
    entity = Entity(
        id=uuid.uuid4(),
        project_id=project.id,
        entity_type=entity_type,
        canonical_name=name,
        archived_at=datetime.now(timezone.utc) if archived else None,
    )
    session.add(entity)
    session.flush()
    return entity


def _relationship_type(
    session: Session,
    project: Project,
    *,
    name: str,
    from_type: str,
    to_type: str,
) -> RelationshipTypeDefinition:
    relationship_type = RelationshipTypeDefinition(
        id=uuid.uuid4(),
        project_id=project.id,
        name=name,
        display_name=name.replace("_", " ").title(),
        from_entity_type=from_type,
        to_entity_type=to_type,
        cardinality="many_to_many",
    )
    session.add(relationship_type)
    session.flush()
    return relationship_type


def _relationship(
    session: Session,
    project: Project,
    *,
    from_entity: Entity,
    to_entity: Entity,
    relationship_type: str,
) -> EntityRelationship:
    relationship = EntityRelationship(
        id=uuid.uuid4(),
        project_id=project.id,
        from_entity_id=from_entity.id,
        to_entity_id=to_entity.id,
        relationship_type=relationship_type,
    )
    session.add(relationship)
    session.flush()
    return relationship


def _data_table(
    project: Project, *, table_id: uuid.UUID, name: str, archived: bool = False
) -> DataTable:
    return DataTable(
        id=table_id,
        project_id=project.id,
        display_name=name,
        pg_table_name=f"data_{name}",
        columns=[],
        row_count=0,
        status="active",
        archived_at=datetime.now(timezone.utc) if archived else None,
    )


def _projection_run(
    project: Project,
    *,
    source_asset_id: uuid.UUID,
    status: str,
    failure_summary: str | None,
    metadata_json: dict | None = None,
) -> OntologyProjectionRun:
    return OntologyProjectionRun(
        project_id=project.id,
        source_asset_kind="datatable",
        source_asset_id=source_asset_id,
        projector_id="ontology_contract",
        write_scope=f"contract:datatable:{source_asset_id}:tabular_ontology",
        status=status,
        failure_summary=failure_summary,
        completed_at=datetime.now(timezone.utc),
        metadata_json=metadata_json or {},
    )


def _projection_edge(
    session: Session,
    projection: NetworkGraphProjection,
    from_entity: Entity,
    to_entity: Entity,
    *,
    index: int,
) -> NetworkGraphProjectionEdge:
    # A projected edge takes its access from the relationship it draws.
    relationship = EntityRelationship(
        project_id=projection.project_id,
        from_entity_id=from_entity.id,
        to_entity_id=to_entity.id,
        relationship_type="test_edge",
    )
    session.add(relationship)
    session.flush()
    return NetworkGraphProjectionEdge(
        id=uuid.uuid4(),
        projection_id=projection.id,
        relationship_id=relationship.id,
        from_entity_id=from_entity.id,
        to_entity_id=to_entity.id,
        relationship_type="test_edge",
        lod_rank=index,
    )
