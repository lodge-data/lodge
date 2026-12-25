"""Scale-probe coverage for sparse graph-revision relationship recovery."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlmodel import Session

from backend.core.network.projections.signature import network_graph_signature
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.identity_resolution import (
    GRAPH_REVISION_ACTIVE,
    EntityGraphRevision,
    EntityGraphRevisionMembership,
    EntityIdentifierClaim,
)
from backend.models.projects.projects import Project
from backend.models.workspaces.network_graph_projections import NetworkGraphProjection
from backend.modules.ontology.e2e_scale.gates import OntologyE2EScaleGateConfig
from backend.modules.ontology.identity_resolution.contracts import seed_identity_namespaces
from backend.scripts.ontology.ontology_scale_probe import (
    _active_revision,
    _parse_args,
    _revision_payload,
    _revision_recovered_edge_count,
    collect_probe,
)


def test_scale_probe_recovery_uses_effective_revision_memberships(
    db_session: Session,
    project: Project,
) -> None:
    canonical = Entity(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="author",
        canonical_name="Ada Lovelace",
    )
    merged = Entity(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="author",
        canonical_name="A. Lovelace",
        archived_at=datetime.now(timezone.utc),
    )
    target = Entity(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="publication",
        canonical_name="Compiler Notes",
    )
    db_session.add_all([canonical, merged, target])
    db_session.flush()
    relationship = EntityRelationship(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=merged.id,
        to_entity_id=target.id,
        relationship_type="authored",
    )
    revision = EntityGraphRevision(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=1,
        status=GRAPH_REVISION_ACTIVE,
        source_kind="test",
        metadata_json={"membership_mode": "canonical_overrides"},
    )
    db_session.add_all([relationship, revision])
    db_session.flush()
    db_session.add(
        EntityGraphRevisionMembership(
            tenant_id=project.tenant_id,
            project_id=project.id,
            revision_id=revision.id,
            canonical_entity_id=canonical.id,
            member_entity_id=merged.id,
            membership_status="merged",
        )
    )
    project.active_entity_graph_revision_id = revision.id
    db_session.add(project)
    db_session.commit()

    recovered = _revision_recovered_edge_count(
        db_session,
        project,
        active_revision_id=revision.id,
    )

    assert recovered == 1


def test_scale_probe_revision_payload_reports_compact_effective_counts(
    db_session: Session,
    project: Project,
) -> None:
    entity = Entity(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="author",
        canonical_name="Ada Lovelace",
    )
    revision = EntityGraphRevision(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=1,
        status=GRAPH_REVISION_ACTIVE,
        source_kind="test",
        metadata_json={"membership_mode": "canonical_overrides", "membership_count": 1},
    )
    db_session.add_all([entity, revision])
    db_session.commit()

    payload = _revision_payload(db_session, revision)

    assert payload is not None
    assert payload["membership_storage"] == "compact_overrides"
    assert payload["membership_table_rows"] == 0
    assert payload["active_read_model_entities"] == 1
    assert payload["effective_merged_members"] == 0
    assert payload["merged_membership_count"] == 0
    assert payload["direct_merged_membership_rows"] == 0
    assert payload["expected_membership_count"] == 1
    assert payload["membership_count_matches_read_model"] is True


def test_scale_probe_active_revision_uses_project_pointer(
    db_session: Session,
    project: Project,
) -> None:
    revision = EntityGraphRevision(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=1,
        status=GRAPH_REVISION_ACTIVE,
        source_kind="test",
    )
    db_session.add(revision)
    db_session.commit()

    assert _active_revision(db_session, project) is None

    project.active_entity_graph_revision_id = revision.id
    db_session.add(project)
    db_session.commit()

    assert _active_revision(db_session, project).id == revision.id


def test_scale_probe_active_revision_rejects_inactive_project_pointer(
    db_session: Session,
    project: Project,
) -> None:
    revision = EntityGraphRevision(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=1,
        status="draft",
        source_kind="test",
    )
    project.active_entity_graph_revision_id = revision.id
    db_session.add_all([revision, project])
    db_session.commit()

    assert _active_revision(db_session, project) is None


def test_scale_probe_can_include_storage_diagnostics(
    db_session: Session,
    project: Project,
) -> None:
    db_session.add(
        Entity(
            id=uuid.uuid4(),
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="author",
            canonical_name="Ada Lovelace",
        )
    )
    db_session.commit()
    _add_active_revision(db_session, project)
    _add_fresh_projection(db_session, project, node_count=1, edge_count=0)

    quick_payload = collect_probe(db_session, project_id=project.id)
    storage_payload = collect_probe(
        db_session,
        project_id=project.id,
        include_storage=True,
        storage_gate_config=OntologyE2EScaleGateConfig(max_database_mib=0),
    )

    assert "storage" not in quick_payload
    assert "storage_health_findings" not in quick_payload
    assert quick_payload["gate_status"] == "pass"
    assert storage_payload["storage"]["database_bytes"] > 0
    assert "entities" in storage_payload["storage"]["tables"]
    assert storage_payload["storage_health_findings"] == storage_payload["storage"][
        "health_findings"
    ]
    assert storage_payload["gate_status"] == "fail"
    assert storage_payload["largest_tables"] == storage_payload["storage"]["top_tables"]
    assert storage_payload["largest_tables"][0]["table"]
    assert storage_payload["largest_indexes"] == storage_payload["storage"]["top_indexes"]
    assert storage_payload["storage_budget_failures"] == [
        (
            "database footprint "
            f"{storage_payload['storage']['database_mib']:.3f} MiB exceeds budget 0.000 MiB"
        )
    ]


def test_scale_probe_fails_when_network_projection_is_missing(
    db_session: Session,
    project: Project,
) -> None:
    db_session.add(
        Entity(
            id=uuid.uuid4(),
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="author",
            canonical_name="Ada Lovelace",
        )
    )
    db_session.commit()

    payload = collect_probe(db_session, project_id=project.id)

    assert payload["gate_status"] == "fail"
    assert payload["projection"]["status"] == "missing"
    assert payload["projection_health_failures"] == ["network projection is missing"]


def test_scale_probe_fails_when_network_projection_is_stale(
    db_session: Session,
    project: Project,
) -> None:
    db_session.add(
        Entity(
            id=uuid.uuid4(),
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="author",
            canonical_name="Ada Lovelace",
        )
    )
    db_session.commit()
    _add_projection(
        db_session,
        project,
        graph_signature="stale-signature",
        node_count=1,
        edge_count=0,
    )

    payload = collect_probe(db_session, project_id=project.id)

    assert payload["gate_status"] == "fail"
    assert payload["projection"]["status"] == "stale"
    assert payload["projection_health_failures"] == [
        "network projection status is 'stale', expected 'fresh'"
    ]


def test_scale_probe_fails_when_network_projection_counts_drift(
    db_session: Session,
    project: Project,
) -> None:
    db_session.add(
        Entity(
            id=uuid.uuid4(),
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="author",
            canonical_name="Ada Lovelace",
        )
    )
    db_session.commit()
    _add_fresh_projection(db_session, project, node_count=0, edge_count=0)

    payload = collect_probe(db_session, project_id=project.id)

    assert payload["gate_status"] == "fail"
    assert payload["projection"]["status"] == "fresh"
    assert payload["projection_health_failures"] == [
        "network projection node count does not match active eligible entities"
    ]


def test_scale_probe_fails_source_defined_claim_rerun_duplicates(
    db_session: Session,
    project: Project,
) -> None:
    namespace = {
        row.name: row
        for row in seed_identity_namespaces(db_session, tenant_id=project.tenant_id)
    }["openalex_work_id"]
    entity = Entity(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="authorship",
        canonical_name="Ada Lovelace authors Compiler Notes",
    )
    source_asset_id = uuid.uuid4()
    mapping_id = uuid.uuid4()
    db_session.add(entity)
    db_session.flush()
    for transaction_id in ("old", "new"):
        db_session.add(
            EntityIdentifierClaim(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_id=entity.id,
                entity_type_name="authorship",
                namespace_id=namespace.id,
                namespace_name=namespace.name,
                raw_value="https://openalex.org/W123",
                normalized_value="W123",
                source_asset_kind="datatable",
                source_asset_id=source_asset_id,
                source_locator={"row_key": "row-1", "transaction_id": transaction_id},
                validation_status="valid",
                metadata_json={
                    "source": "tabular_mapping.identity_resolution",
                    "mapping_id": str(mapping_id),
                    "source_column": "work_id",
                },
            )
        )
    db_session.commit()

    payload = collect_probe(db_session, project_id=project.id)

    claim_health = payload["identifier_claims"]["source_defined_duplicate_active_claims"]
    assert payload["gate_status"] == "fail"
    assert claim_health["summary"] == {
        "duplicate_groups": 1,
        "redundant_active_claims": 1,
        "largest_group": 2,
    }
    assert payload["source_defined_claim_health_findings"] == [
        {
            "severity": "error",
            "code": "source_defined_identifier_claim_rerun_duplicates",
            "redundant_active_claims": 1,
            "duplicate_groups": 1,
            "largest_group": 2,
            "message": (
                "Source-defined tabular identifier claims contain duplicate active "
                "rerun evidence rows. Run the source-defined claim cleanup before "
                "trusting scale or resolution measurements."
            ),
            "samples": claim_health["top"],
        }
    ]


def test_scale_probe_parse_args_can_enable_storage() -> None:
    args = _parse_args(
        [
            "--include-storage",
            "--max-database-mib",
            "10",
            "--max-table-mib",
            "entities=5",
            "--max-table-bytes-per-row",
            "entities=100",
            "--max-table-index-to-heap-ratio",
            "entities=2",
            "--max-table-estimated-dead-row-ratio",
            "entities=0.1",
            "--strict",
            "--json",
        ]
    )

    assert args.include_storage is True
    assert args.max_database_mib == 10
    assert args.max_table_mib == {"entities": 5}
    assert args.max_table_bytes_per_row == {"entities": 100}
    assert args.max_table_index_to_heap_ratio == {"entities": 2}
    assert args.max_table_estimated_dead_row_ratio == {"entities": 0.1}
    assert args.strict is True
    assert args.json is True


def _add_fresh_projection(
    db_session: Session,
    project: Project,
    *,
    node_count: int,
    edge_count: int,
) -> NetworkGraphProjection:
    return _add_projection(
        db_session,
        project,
        graph_signature=network_graph_signature(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
        ),
        node_count=node_count,
        edge_count=edge_count,
    )


def _add_active_revision(
    db_session: Session,
    project: Project,
) -> EntityGraphRevision:
    revision = EntityGraphRevision(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=1,
        status=GRAPH_REVISION_ACTIVE,
        source_kind="test",
        metadata_json={"membership_mode": "canonical_overrides", "membership_count": 1},
    )
    project.active_entity_graph_revision_id = revision.id
    db_session.add_all([revision, project])
    db_session.commit()
    return revision


def _add_projection(
    db_session: Session,
    project: Project,
    *,
    graph_signature: str,
    node_count: int,
    edge_count: int,
) -> NetworkGraphProjection:
    projection = NetworkGraphProjection(
        tenant_id=project.tenant_id,
        project_id=project.id,
        graph_signature=graph_signature,
        layout_algorithm="test",
        node_count=node_count,
        edge_count=edge_count,
        community_count=0,
        metadata_json={
            "active_entity_graph_revision_id": (
                str(project.active_entity_graph_revision_id)
                if project.active_entity_graph_revision_id is not None
                else None
            )
        },
    )
    db_session.add(projection)
    db_session.commit()
    return projection
