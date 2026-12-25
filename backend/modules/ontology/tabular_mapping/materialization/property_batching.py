"""Bounded property-evidence drain helpers."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from sqlmodel import Session

from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.projection.contract import ProjectionEnvelope
from backend.modules.ontology.tabular_mapping.common import MappingValidation
from backend.modules.ontology.tabular_mapping.materialization.provenance import (
    write_tabular_property_provenance,
    write_tabular_property_provenance_set_based,
)
from backend.modules.ontology.tabular_mapping.materialization.set_based_property_provenance import (
    PropertyProvenanceWriteSummary,
)
from backend.modules.ontology.tabular_mapping.materialization.state import MaterializedRows


def drain_set_based_property_provenance(
    session: Session,
    *,
    mapping: TabularOntologyMapping,
    datatable: DataTable,
    run: TabularOntologyMaterializationRun,
    validation: MappingValidation,
    tenant_id: Any,
    projection_envelope: ProjectionEnvelope,
    relationship_projection_envelope: ProjectionEnvelope,
    emitter: dict[str, Any],
    contribution_ids: list[Any],
    result: MaterializedRows,
    timed: Callable[..., None],
    set_based_writer: Callable[
        ..., PropertyProvenanceWriteSummary
    ] = write_tabular_property_provenance_set_based,
) -> PropertyProvenanceWriteSummary:
    """Write entity evidence set-wise and relationship evidence in one batch."""

    write_summary = PropertyProvenanceWriteSummary(0, 0, 0, 0, 0)

    def write_entity_rows() -> None:
        nonlocal write_summary
        write_summary = set_based_writer(
            session,
            mapping=mapping,
            datatable=datatable,
            run=run,
            validation=validation,
            tenant_id=tenant_id,
            entity_projection_envelope=projection_envelope,
            property_provenance_emitter=emitter,
            contribution_ids=contribution_ids,
        )

    timed("property_provenance_set_based", write_entity_rows, items=len(contribution_ids))
    if result.pending_relationship_property_provenance:
        timed(
            "relationship_property_provenance_write",
            lambda: write_tabular_property_provenance(
                session,
                mapping=mapping,
                datatable=datatable,
                run=run,
                validation=validation,
                tenant_id=tenant_id,
                entity_projection_envelope=projection_envelope,
                relationship_projection_envelope=relationship_projection_envelope,
                property_provenance_emitter=emitter,
                pending_entity_property_provenance=[],
                pending_relationship_property_provenance=(
                    result.pending_relationship_property_provenance
                ),
            ),
            items=len(result.pending_relationship_property_provenance),
        )
    return write_summary


def record_property_provenance_summary(
    session: Session,
    run: TabularOntologyMaterializationRun,
    write_summary: PropertyProvenanceWriteSummary,
) -> None:
    """Dirty the run only after progress-producing writes, just before commit."""
    policy = dict((run.execution_options or {}).get("large_run_policy") or {})
    telemetry = dict(policy.get("telemetry") or {})
    telemetry["property_provenance_rows"] = (
        int(telemetry.get("property_provenance_rows", 0)) + write_summary.desired
    )
    telemetry["property_provenance_inserted"] = (
        int(telemetry.get("property_provenance_inserted", 0)) + write_summary.inserted
    )
    telemetry["property_provenance_updated"] = (
        int(telemetry.get("property_provenance_updated", 0)) + write_summary.updated
    )
    telemetry["property_provenance_reused"] = (
        int(telemetry.get("property_provenance_reused", 0)) + write_summary.reused
    )
    telemetry["property_provenance_deleted"] = (
        int(telemetry.get("property_provenance_deleted", 0)) + write_summary.deleted
    )
    policy["telemetry"] = telemetry
    run.execution_options = {**(run.execution_options or {}), "large_run_policy": policy}
    session.add(run)


__all__ = ["drain_set_based_property_provenance", "record_property_provenance_summary"]
