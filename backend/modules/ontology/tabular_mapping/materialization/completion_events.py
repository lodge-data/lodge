"""Publish lineage and domain-event evidence for a materialized mapping."""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session

from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.assets import AssetKind
from backend.modules.events.bus import build_domain_event, publish_and_persist
from backend.modules.lineage import record_edge, record_materialization
from backend.modules.lineage.materialization_contract import build_materialization_event_payload
from backend.modules.ontology.tabular_mapping.materialization.input_writes import (
    materialization_input_write,
)
from backend.modules.ontology.tabular_mapping.materialization.verification import (
    materialization_verification_basis,
)


def _record_materialization_outputs(
    session: Session,
    *,
    run: TabularOntologyMaterializationRun,
    mapping: TabularOntologyMapping,
    datatable: DataTable,
    tenant_id: uuid.UUID | None,
    actor_id: uuid.UUID | None,
    projection_run: Any,
    materialization_context: dict[str, Any],
    lineage_emitter: Any,
    row_count: int,
    entity_count: int,
    relationship_count: int,
    failure_count: int,
    materialization_status: str,
) -> Any:
    edge_id = uuid.uuid4()
    with materialization_input_write(session, "asset_edge", [edge_id]):
        record_edge(
            session,
            upstream_kind=AssetKind.DATATABLE,
            upstream_id=datatable.id,
            downstream_kind=AssetKind.TABULAR_ONTOLOGY_MAPPING,
            downstream_id=mapping.id,
            edge_type="produces",
            edge_metadata={
                "mapping_id": str(mapping.id),
                "materialization_run_id": str(run.id),
                "mapping_version": mapping.version,
            },
            tenant_id=tenant_id,
            created_by=actor_id,
            emitter=lineage_emitter,
            edge_id=edge_id,
        )
    materialization_metadata = build_materialization_event_payload(
        base={
            "verification_basis": materialization_verification_basis(
                run, failure_count=failure_count
            ),
            "datatable_id": str(datatable.id),
            "run_id": str(run.id),
            "status": materialization_status,
            "row_count": row_count,
            "entity_count": entity_count,
            "relationship_count": relationship_count,
            "failed_row_count": failure_count,
            "mapping_version": mapping.version,
            "ontology_projection_run_id": str(projection_run.id),
        },
        producer_kind="tabular_ontology",
        producer_id=mapping.id,
        materialization_role="ontology_mapping",
        target_asset_kind=AssetKind.TABULAR_ONTOLOGY_MAPPING,
        target_asset_id=mapping.id,
        target_mode="commit_existing",
        source_asset_kind=AssetKind.DATATABLE,
        source_asset_id=datatable.id,
        transaction_id=run.source_transaction_id,
        materialization_context=materialization_context,
    )
    materialization = record_materialization(
        session,
        asset_kind=AssetKind.TABULAR_ONTOLOGY_MAPPING,
        asset_id=mapping.id,
        run_id=None,
        metadata=materialization_metadata,
        tenant_id=tenant_id,
        project_id=mapping.project_id,
        emitter=lineage_emitter,
    )
    publish_and_persist(
        session,
        build_domain_event(
            tenant_id=tenant_id,
            actor_id=actor_id,
            verb="ontology.tabular.materialized",
            asset_kind=AssetKind.DATATABLE.value,
            asset_id=datatable.id,
            project_id=datatable.project_id,
            payload=build_materialization_event_payload(
                base={
                    "verification_basis": materialization_verification_basis(
                        run, failure_count=failure_count
                    ),
                    "mapping_id": str(mapping.id),
                    "run_id": str(run.id),
                    "row_count": row_count,
                    "entity_count": entity_count,
                    "relationship_count": relationship_count,
                    "failed_row_count": failure_count,
                    "mapping_version": mapping.version,
                    "ontology_projection_run_id": str(projection_run.id),
                },
                producer_kind="tabular_ontology",
                producer_id=mapping.id,
                materialization_role="ontology_mapping",
                target_asset_kind=AssetKind.TABULAR_ONTOLOGY_MAPPING,
                target_asset_id=mapping.id,
                target_mode="commit_existing",
                transaction_id=run.source_transaction_id,
                materialization_id=materialization.id,
                source_asset_kind=AssetKind.DATATABLE,
                source_asset_id=datatable.id,
                materialization_context=materialization_context,
            ),
        ),
    )
    return materialization
