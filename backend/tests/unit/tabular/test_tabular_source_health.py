"""Tests for tabular ontology source-storage health checks."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import IO, Iterator

from pytest import MonkeyPatch
from sqlmodel import Session, select

from backend.models.events.domain_events import DomainEvent
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.identity_resolution import EntityIdentifierClaim, IdentityNamespace
from backend.models.knowledge.ontology_entity_contributions import OntologyEntityContribution
from backend.models.knowledge.ontology_relationship_contributions import (
    OntologyRelationshipContribution,
)
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.files import CONTENT_DATA, DataTableFile
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    EntityTimeSeriesPropertyRef,
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.models.tables.transactions import DataTableTransaction
from backend.models.workspaces.network_graph_projections import NetworkGraphProjection
from backend.modules.assets.types import AssetKind
from backend.modules.object_storage.base import (
    ObjectStorageBackend,
    ObjectStorageError,
    ObjectStorageHealth,
    StorageUsage,
    StoredObject,
)
from backend.modules.ontology.projection_registry.deterministic_relationships import (
    tabular_relationship_projector_id,
    tabular_relationship_write_scope,
)
from backend.modules.ontology.tabular_mapping.sources.health import (
    SOURCE_HEALTH_METADATA_KEY,
    deactivate_unreadable_active_mappings,
    project_active_mapping_source_health,
)


def test_source_health_marks_missing_transaction_blob_unreadable(
    db_session: Session,
    project: Project,
) -> None:
    mapping = _seed_unreadable_mapping(db_session, project)

    payload = project_active_mapping_source_health(db_session, project=project)

    assert payload["active_mappings_scanned"] == 1
    assert payload["unreadable_mappings"] == 1
    detail = payload["details"][0]
    assert detail["mapping_id"] == str(mapping.id)
    assert "missing object-storage blob" in detail["reason"]


def test_deactivate_unreadable_active_mappings_records_reason_and_event(
    db_session: Session,
    project: Project,
) -> None:
    mapping = _seed_unreadable_mapping(db_session, project)

    result = deactivate_unreadable_active_mappings(
        db_session,
        project=project,
        actor_id=None,
    )
    db_session.commit()
    db_session.refresh(mapping)

    assert result["deactivated_mappings"] == 1
    assert mapping.status == "superseded"
    health = mapping.mapping_config[SOURCE_HEALTH_METADATA_KEY]
    assert health["action"] == "deactivated_unreadable_source"
    assert "missing object-storage blob" in health["reason"]
    event = db_session.scalars(
        select(DomainEvent).where(
            DomainEvent.verb == "ontology.tabular.mapping.deactivated_unreadable_source",
            DomainEvent.asset_id == mapping.datatable_id,
        )
    ).one()
    assert event.payload["mapping_id"] == str(mapping.id)


def test_deactivate_unreadable_active_mappings_quarantines_unsupported_outputs(
    db_session: Session,
    project: Project,
) -> None:
    fixture = _seed_unreadable_mapping_outputs(db_session, project)

    result = deactivate_unreadable_active_mappings(
        db_session,
        project=project,
        actor_id=None,
    )
    db_session.commit()

    archived_entity = db_session.get(Entity, fixture["sole_entity_id"])
    supported_entity = db_session.get(Entity, fixture["supported_entity_id"])
    claim = db_session.get(EntityIdentifierClaim, fixture["claim_id"])

    assert result["deactivated_mappings"] == 1
    assert result["quarantine"] == {
        "archived_entities": 1,
        "deleted_relationship_edges": 1,
        "deleted_relationship_contributions": 2,
        "revoked_identifier_claims": 1,
        "deleted_time_series_refs": 1,
    }
    assert archived_entity is not None
    assert archived_entity.archived_at is not None
    assert supported_entity is not None
    assert supported_entity.archived_at is None
    assert db_session.get(EntityRelationship, fixture["relationship_id"]) is None
    assert db_session.get(EntityRelationship, fixture["supported_relationship_id"]) is not None
    assert (
        db_session.get(OntologyRelationshipContribution, fixture["relationship_claim_id"]) is None
    )
    assert (
        db_session.get(
            OntologyRelationshipContribution,
            fixture["supported_tabular_relationship_claim_id"],
        )
        is None
    )
    assert (
        db_session.get(
            OntologyRelationshipContribution,
            fixture["supported_external_relationship_claim_id"],
        )
        is not None
    )
    assert db_session.get(EntityTimeSeriesPropertyRef, fixture["time_series_ref_id"]) is None
    projections = db_session.exec(select(NetworkGraphProjection)).all()
    assert len(projections) == 1
    assert projections[0].metadata_json["active_entity_graph_revision_id"] == "__invalidated__"
    assert claim is not None
    assert claim.revoked_at is not None
    assert claim.metadata_json["source_health"]["action"] == "revoked_unreadable_source"


def test_storage_backend_errors_are_unknown_and_not_deactivated(
    db_session: Session,
    project: Project,
    monkeypatch: MonkeyPatch,
) -> None:
    mapping = _seed_unreadable_mapping(db_session, project)
    monkeypatch.setattr(
        "backend.modules.ontology.tabular_mapping.sources.health.get_object_storage",
        _UnavailableStorageBackend,
    )

    payload = project_active_mapping_source_health(db_session, project=project)
    result = deactivate_unreadable_active_mappings(
        db_session,
        project=project,
        actor_id=None,
    )
    db_session.commit()
    db_session.refresh(mapping)

    assert payload["unknown_mappings"] == 1
    assert payload["unreadable_mappings"] == 0
    assert "existence check failed" in payload["details"][0]["reason"]
    assert result["deactivated_mappings"] == 0
    assert mapping.status == "active"


def _seed_unreadable_mapping(db_session: Session, project: Project) -> TabularOntologyMapping:
    datatable = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Lost source table",
        pg_table_name=f"data_{project.id.hex[:8]}_lost_source",
        columns=[
            {"name": "external_id", "type": "TEXT"},
            {"name": "name", "type": "TEXT"},
        ],
        row_count=1,
        source_filename="lost.csv",
        status="active",
    )
    db_session.add(datatable)
    db_session.flush()
    transaction = DataTableTransaction(
        tenant_id=project.tenant_id,
        datatable_id=datatable.id,
        transaction_type="snapshot",
        parquet_object_key=(
            f"datatables/{project.id}/{datatable.id}/transactions/{uuid.uuid4()}.parquet"
        ),
        row_count=1,
        committed_at=datetime.now(timezone.utc),
        schema_snapshot=datatable.columns,
        idempotency_key=f"missing-blob-{datatable.id}",
    )
    db_session.add(transaction)
    db_session.flush()
    db_session.add(
        DataTableFile(
            tenant_id=project.tenant_id,
            datatable_id=datatable.id,
            content=CONTENT_DATA,
            parquet_object_key=transaction.parquet_object_key,
            row_count=1,
            size_bytes=128,
            begin_transaction_id=transaction.id,
            file_order=0,
        )
    )
    datatable.live_transaction_id = transaction.id
    mapping = TabularOntologyMapping(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=datatable.id,
        version=1,
        status="active",
        name="Lost Source",
        schema_fingerprint="lost",
        mapping_config={
            "entity_type": "lost_source",
            "identity_columns": ["external_id"],
            "name_column": "name",
            "property_mappings": [],
        },
    )
    db_session.add(mapping)
    db_session.commit()
    return mapping


def _seed_unreadable_mapping_outputs(
    db_session: Session,
    project: Project,
) -> dict[str, uuid.UUID]:
    mapping = _seed_unreadable_mapping(db_session, project)
    run = TabularOntologyMaterializationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=mapping.datatable_id,
        mapping_id=mapping.id,
        source_transaction_id=None,
        schema_fingerprint=mapping.schema_fingerprint,
        status="completed",
        row_count=2,
        entity_count=2,
        relationship_count=1,
    )
    sole_entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="lost_source",
        canonical_name="Only In Lost Source",
        source_asset_kind=AssetKind.DATATABLE.value,
        source_asset_id=mapping.datatable_id,
    )
    supported_entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="lost_source",
        canonical_name="Also In Document Projection",
        source_asset_kind=AssetKind.DATATABLE.value,
        source_asset_id=mapping.datatable_id,
    )
    target_entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="target",
        canonical_name="Target",
    )
    namespace = IdentityNamespace(
        tenant_id=project.tenant_id,
        name=f"source_key_{mapping.id.hex[:8]}",
        display_name="Source key",
    )
    db_session.add_all([run, sole_entity, supported_entity, target_entity, namespace])
    db_session.flush()
    relationship = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=sole_entity.id,
        to_entity_id=target_entity.id,
        relationship_type="related_to",
        projector_id=tabular_relationship_projector_id(mapping.id),
        write_scope=tabular_relationship_write_scope(mapping.id),
    )
    db_session.add(relationship)
    db_session.flush()
    supported_relationship = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=supported_entity.id,
        to_entity_id=target_entity.id,
        relationship_type="related_to",
        projector_id=tabular_relationship_projector_id(mapping.id),
        write_scope=tabular_relationship_write_scope(mapping.id),
    )
    db_session.add(supported_relationship)
    db_session.flush()
    relationship_claim = OntologyRelationshipContribution(
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.DATATABLE.value,
        source_asset_id=mapping.datatable_id,
        contribution_key="row-1:related",
        relationship_type=relationship.relationship_type,
        from_entity_id=relationship.from_entity_id,
        to_entity_id=relationship.to_entity_id,
        relationship_id=relationship.id,
        status="active",
        projector_id=tabular_relationship_projector_id(mapping.id),
        write_scope=tabular_relationship_write_scope(mapping.id),
    )
    supported_tabular_relationship_claim = OntologyRelationshipContribution(
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.DATATABLE.value,
        source_asset_id=mapping.datatable_id,
        contribution_key="row-2:related",
        relationship_type=supported_relationship.relationship_type,
        from_entity_id=supported_relationship.from_entity_id,
        to_entity_id=supported_relationship.to_entity_id,
        relationship_id=supported_relationship.id,
        status="active",
        projector_id=tabular_relationship_projector_id(mapping.id),
        write_scope=tabular_relationship_write_scope(mapping.id),
    )
    supported_external_relationship_claim = OntologyRelationshipContribution(
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.DOCUMENT.value,
        source_asset_id=uuid.uuid4(),
        contribution_key="document-supported-relationship",
        relationship_type=supported_relationship.relationship_type,
        from_entity_id=supported_relationship.from_entity_id,
        to_entity_id=supported_relationship.to_entity_id,
        relationship_id=supported_relationship.id,
        status="active",
        projector_id="test-document-projector",
        write_scope="test-document-scope",
    )
    claim = EntityIdentifierClaim(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_id=sole_entity.id,
        entity_type_name=sole_entity.entity_type,
        namespace_id=namespace.id,
        namespace_name=namespace.name,
        raw_value="lost-1",
        normalized_value="lost-1",
        source_asset_kind=AssetKind.DATATABLE.value,
        source_asset_id=mapping.datatable_id,
    )
    time_series_ref = EntityTimeSeriesPropertyRef(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_id=sole_entity.id,
        mapping_id=mapping.id,
        materialization_run_id=run.id,
        datatable_id=mapping.datatable_id,
        property_name="value_history",
        timestamp_column="observed_at",
        value_column="value",
        value_type="number",
        identity_filter={"external_id": "lost-1"},
    )
    db_session.add_all(
        [
            relationship_claim,
            supported_tabular_relationship_claim,
            supported_external_relationship_claim,
            claim,
            time_series_ref,
        ]
    )
    db_session.flush()
    for entity, row_key in ((sole_entity, "row-1"), (supported_entity, "row-2")):
        db_session.add(
            EntityTabularContribution(
                tenant_id=project.tenant_id,
                project_id=project.id,
                datatable_id=mapping.datatable_id,
                mapping_id=mapping.id,
                materialization_run_id=run.id,
                entity_id=entity.id,
                source_transaction_id=None,
                row_key=row_key,
                source_columns={},
                identity_values={"external_id": row_key},
            )
        )
    db_session.add(
        EntityTabularContribution(
            tenant_id=project.tenant_id,
            project_id=project.id,
            datatable_id=mapping.datatable_id,
            mapping_id=mapping.id,
            materialization_run_id=run.id,
            relationship_id=relationship.id,
            source_transaction_id=None,
            row_key="row-1",
            relationship_key="row-1:related",
            source_columns={},
            identity_values={"external_id": "lost-1"},
        )
    )
    db_session.add(
        EntityTabularContribution(
            tenant_id=project.tenant_id,
            project_id=project.id,
            datatable_id=mapping.datatable_id,
            mapping_id=mapping.id,
            materialization_run_id=run.id,
            relationship_id=supported_relationship.id,
            source_transaction_id=None,
            row_key="row-2",
            relationship_key="row-2:related",
            source_columns={},
            identity_values={"external_id": "row-2"},
        )
    )
    db_session.add(
        OntologyEntityContribution(
            tenant_id=project.tenant_id,
            project_id=project.id,
            source_asset_kind=AssetKind.DATATABLE.value,
            source_asset_id=uuid.uuid4(),
            contribution_key="document-supported-entity",
            extractor_id="test",
            entity_type=supported_entity.entity_type,
            entity_name=supported_entity.canonical_name,
            canonical_entity_id=supported_entity.id,
            status="extracted",
        )
    )
    db_session.add(
        NetworkGraphProjection(
            tenant_id=project.tenant_id,
            project_id=project.id,
            graph_signature="stale",
            layout_algorithm="test",
            node_count=1,
            edge_count=1,
        )
    )
    db_session.commit()
    return {
        "sole_entity_id": sole_entity.id,
        "supported_entity_id": supported_entity.id,
        "relationship_id": relationship.id,
        "supported_relationship_id": supported_relationship.id,
        "relationship_claim_id": relationship_claim.id,
        "supported_tabular_relationship_claim_id": supported_tabular_relationship_claim.id,
        "supported_external_relationship_claim_id": supported_external_relationship_claim.id,
        "claim_id": claim.id,
        "time_series_ref_id": time_series_ref.id,
    }


class _UnavailableStorageBackend(ObjectStorageBackend):
    def put(
        self,
        key: str,
        data: bytes | IO[bytes],
        *,
        content_type: str | None = None,
    ) -> StoredObject:
        raise ObjectStorageError("storage backend unavailable")

    def get(self, key: str) -> bytes:
        raise ObjectStorageError("storage backend unavailable")

    def delete(self, key: str) -> None:
        raise ObjectStorageError("storage backend unavailable")

    def exists(self, key: str) -> bool:
        raise ObjectStorageError("storage backend unavailable")

    def stored_size(self, key: str) -> int:
        raise ObjectStorageError("storage backend unavailable")

    def usage(self, *, complete: bool = False) -> StorageUsage:
        return StorageUsage(backend_type="unavailable", total_bytes=0, object_count=0)

    def health_check(self) -> ObjectStorageHealth:
        return ObjectStorageHealth(
            backend_type="unavailable",
            writable=False,
            error="storage backend unavailable",
        )

    def generate_download_url(self, key: str, *, expires_in_seconds: int = 300) -> str:
        raise ObjectStorageError("storage backend unavailable")

    def list(self, prefix: str = "") -> Iterator[str]:
        raise ObjectStorageError("storage backend unavailable")
