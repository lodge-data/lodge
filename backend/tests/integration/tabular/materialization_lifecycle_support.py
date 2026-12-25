"""Execute real materialization lifecycle checks with explicit producer attribution."""

from __future__ import annotations

import uuid

from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun
from backend.modules.ontology import tabular_mapping


def _run(session, mapping, table, project, *, force=False, checkpoint=None, pipeline_context=False):
    from backend.modules.ontology.projection.materialization_dependencies import (
        relationship_dependency_fingerprint,
    )

    options = {
        "relationship_dependency_fingerprint": relationship_dependency_fingerprint(
            session, mapping=mapping
        )
    }
    if pipeline_context:
        options["trigger_kind"] = "pipeline"
        options["materialization_context"] = {
            "producer_kind": "managed_pipeline",
            "producer_id": str(uuid.uuid4()),
            "managed_pipeline_run_id": str(uuid.uuid4()),
            "managed_pipeline_run_node_id": str(uuid.uuid4()),
            "managed_pipeline_node_key": "publish",
        }
    if force:
        options["force_rebuild"] = True
    run = TabularOntologyMaterializationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        mapping_id=mapping.id,
        datatable_id=table.id,
        schema_fingerprint=mapping.schema_fingerprint,
        source_transaction_id=table.live_transaction_id,
        actor_id=project.owner_id,
        execution_options=options,
        status="running",
    )
    session.add(run)
    session.flush()
    result = tabular_mapping.materialize_tabular_ontology_mapping(
        session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
        existing_run=run,
        materialization_context=options.get("materialization_context"),
        phase_checkpoint=checkpoint,
    )
    session.commit()
    session.refresh(result)
    assert result.status == "completed", result.failures
    assert result.failed_row_count == 0
    return result
