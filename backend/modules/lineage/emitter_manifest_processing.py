"""Processing-job lineage emitters retain their canonical surface and evidence contracts."""

from typing import Any


def processing_emitter_manifest(entry: Any, call_kind: Any, surface_kind: Any) -> tuple:
    return (
        entry(
            "backend/modules/library/transfers/copy_configuration.py::record_copy::record_edge:1",
            call_kind=call_kind.RECORD_EDGE,
            surface_kind=surface_kind.PROCESSING_JOB,
            surface_id="library_copy",
            locator_contract=(
                "governed source asset to independent copy, with source name and revision time"
            ),
        ),
        entry(
            "backend/api/citations/routes.py::post_citation::record_citations:1",
            call_kind=call_kind.RECORD_CITATIONS,
            surface_kind=surface_kind.PROCESSING_JOB,
            surface_id="manual_citation_write",
            locator_contract="user-selected source and target locators",
        ),
        entry(
            "backend/api/ontology/entity_document_evidence.py::_record_citation::record_citations:1",
            call_kind=call_kind.RECORD_CITATIONS,
            surface_kind=surface_kind.PROCESSING_JOB,
            surface_id="manual_citation_write",
            locator_contract="verified document page/quote locator to entity property locator",
        ),
        entry(
            "backend/api/tables/derivation.py::record_table_derivation::record_edge:1",
            call_kind=call_kind.RECORD_EDGE,
            surface_kind=surface_kind.PROCESSING_JOB,
            surface_id="datatable",
            locator_contract=(
                "user-declared source asset or page_number locator to derived table, with method"
            ),
        ),
        entry(
            "backend/api/ontology/__init__.py::trigger_extraction::materialized_domain_event:1",
            call_kind=call_kind.MATERIALIZED_DOMAIN_EVENT,
            surface_kind=surface_kind.PROCESSING_JOB,
            surface_id="document.chunks",
            locator_contract="document-level admin trigger",
            event_contract="materialization_event_payload",
        ),
        entry(
            "backend/core/agent/_claim_citations.py::record_claim_citations::record_citations:1",
            call_kind=call_kind.RECORD_CITATIONS,
            surface_kind=surface_kind.PROCESSING_JOB,
            surface_id="manual_citation_write",
            locator_contract="agent claim source refs to conversation message claim",
        ),
        entry(
            "backend/core/agent/sql_exec/lineage.py::_emit_ctas_lineage::record_edge:1",
            call_kind=call_kind.RECORD_EDGE,
            surface_kind=surface_kind.PROCESSING_JOB,
            surface_id="transform_run",
            locator_contract="SQL CTAS input to output datatable",
        ),
        entry(
            "backend/core/connectors/lineage/emission.py::emit_connector_output_lineage::record_edge:1",
            call_kind=call_kind.RECORD_EDGE,
            surface_kind=surface_kind.PROCESSING_JOB,
            surface_id="connector_sync",
            locator_contract=(
                "connector root to produced asset, or source record locator to output rows locator"
            ),
        ),
        entry(
            "backend/modules/web_corpus/ontology_bridge.py::publish_web_corpus_document_chunks_materialized::materialized_domain_event:1",
            call_kind=call_kind.MATERIALIZED_DOMAIN_EVENT,
            surface_kind=surface_kind.PROCESSING_JOB,
            surface_id="document.chunks",
            locator_contract="web corpus document chunks trigger",
        ),
        entry(
            "backend/modules/managed_pipelines/agent_task_outputs.py::record_agent_task_input_output_edges::record_edge:1",
            call_kind=call_kind.RECORD_EDGE,
            surface_kind=surface_kind.PROCESSING_JOB,
            surface_id="workflow_agent_task",
            locator_contract="input asset to output asset for workflow agent-task execution",
        ),
        entry(
            "backend/modules/managed_pipelines/agent_task_read_lineage.py::record_agent_read_lineage::record_edge:1",
            call_kind=call_kind.RECORD_EDGE,
            surface_kind=surface_kind.PROCESSING_JOB,
            surface_id="workflow_agent_task",
            locator_contract=(
                "document chunk_index/page_number read by the agent to the operation run, "
                "or to the agent-task conversation when no operation is bound"
            ),
        ),
        entry(
            "backend/modules/managed_pipelines/datatable_materialization_runtime.py::dispatch_datatable_materialization_node::record_materialization:1",
            call_kind=call_kind.RECORD_MATERIALIZATION,
            surface_kind=surface_kind.PROCESSING_JOB,
            surface_id="datatable",
            locator_contract="workflow materialization reference to datatable",
        ),
        entry(
            "backend/modules/managed_pipelines/datatable_materialization_runtime.py::_publish_datatable_materialized_event::materialized_domain_event:1",
            call_kind=call_kind.MATERIALIZED_DOMAIN_EVENT,
            surface_kind=surface_kind.PROCESSING_JOB,
            surface_id="datatable",
            locator_contract="workflow materialization event for datatable",
            event_contract="materialization_event_payload",
        ),
        entry(
            "backend/modules/managed_pipelines/ontology/readiness.py::prepare_table_requests::materialized_domain_event:1",
            call_kind=call_kind.MATERIALIZED_DOMAIN_EVENT,
            surface_kind=surface_kind.PROCESSING_JOB,
            surface_id="datatable",
            locator_contract="workflow materialization event for datatable readiness",
            event_contract="materialization_event_payload",
        ),
        entry(
            "backend/core/ingestion/handlers.py::StructuredTableHandler.handle::record_edge:1",
            call_kind=call_kind.RECORD_EDGE,
            surface_kind=surface_kind.PROCESSING_JOB,
            surface_id="connector_sync",
            locator_contract="document table locator to datatable locator",
        ),
        entry(
            "backend/core/ontology/extraction/single_pass_entities.py::_project_extracted_entity::record_edge:1",
            call_kind=call_kind.RECORD_EDGE,
            surface_kind=surface_kind.PROCESSING_JOB,
            surface_id="entities",
            locator_contract=(
                "document to extracted entity canonical_name property, mirroring the "
                "resolution path's locator shapes so edges from either path dedup"
            ),
        ),
        entry(
            "backend/core/ontology/resolution/support.py::_emit_entity_lineage::record_edge:1",
            call_kind=call_kind.RECORD_EDGE,
            surface_kind=surface_kind.PROCESSING_JOB,
            surface_id="entities",
            locator_contract="document chunk/span to entity",
        ),
        entry(
            "backend/modules/ontology/operations/effects_lineage.py::_record_operation_entity_lineage::record_edge:1",
            call_kind=call_kind.RECORD_EDGE,
            surface_kind=surface_kind.PROCESSING_JOB,
            surface_id="entities",
            locator_contract=(
                "operation run effect_index locator to created entity "
                "canonical_name property locator"
            ),
        ),
        entry(
            "backend/modules/ontology/operations/effects_lineage.py::_record_operation_relationship_lineage::record_edge:1",
            call_kind=call_kind.RECORD_EDGE,
            surface_kind=surface_kind.PROCESSING_JOB,
            surface_id="entities",
            locator_contract=(
                "operation run effect_index locator to created relationship target "
                "entity relationship_id locator"
            ),
        ),
        entry(
            "backend/modules/ontology/operations/effects_lineage.py::_record_operation_property_update_lineage::record_edge:1",
            call_kind=call_kind.RECORD_EDGE,
            surface_kind=surface_kind.PROCESSING_JOB,
            surface_id="entities",
            locator_contract=(
                "operation run effect_index locator to property-updated entity "
                "changed-properties locator"
            ),
        ),
        entry(
            "backend/modules/ontology/operations/effects_lineage.py::"
            "_record_function_run_input_lineage::record_asset_edges_bulk:1",
            call_kind=call_kind.RECORD_ASSET_EDGES_BULK,
            surface_kind=surface_kind.PROCESSING_JOB,
            surface_id="entities",
            locator_contract=(
                "function adapter graph snapshot entities to consuming operation run "
                "(input asset to output asset)"
            ),
        ),
        entry(
            "backend/modules/ontology/hive/evidence.py::attach_crop_evidence::record_citations:1",
            call_kind=call_kind.RECORD_CITATIONS,
            surface_kind=surface_kind.PROCESSING_JOB,
            surface_id="entities",
            locator_contract="observed JPEG file to entity media property locator",
        ),
        entry(
            "backend/modules/ontology/entity_source_links.py::attach_entity_sources::record_edge:1",
            call_kind=call_kind.RECORD_EDGE,
            surface_kind=surface_kind.PROCESSING_JOB,
            surface_id="entity_source_facts",
            locator_contract=(
                "exact document or datatable source-unit locator to resolved ontology entity"
            ),
        ),
        entry(
            "backend/core/ontology/tabular/commit.py::_emit_tabular_agent_entity_lineage::record_edge:1",
            call_kind=call_kind.RECORD_EDGE,
            surface_kind=surface_kind.PROCESSING_JOB,
            surface_id="tabular_agent_entities",
            locator_contract="datatable row to entity",
        ),
        entry(
            "backend/core/tables/ingestion/publication.py::_record_datatable_materialization::record_materialization:1",
            call_kind=call_kind.RECORD_MATERIALIZATION,
            surface_kind=surface_kind.PROCESSING_JOB,
            surface_id="datatable",
            locator_contract="ingested datatable materialization",
        ),
        entry(
            "backend/modules/ontology/operations/function_tables.py::materialize_action_tables.protect::record_edge:1",
            call_kind=call_kind.RECORD_EDGE,
            surface_kind=surface_kind.PROCESSING_JOB,
            surface_id="datatable",
            locator_contract="operation run to produced action function table",
        ),
        entry(
            "backend/core/tables/transactions/common.py::_publish_live_datatable_materialized::materialized_domain_event:1",
            call_kind=call_kind.MATERIALIZED_DOMAIN_EVENT,
            surface_kind=surface_kind.PROCESSING_JOB,
            surface_id="datatable",
            locator_contract="datatable transaction output",
            event_contract="materialization_event_payload",
        ),
        entry(
            "backend/core/transforms/lineage/emitters.py::emit_transform_granular_lineage::record_edge:1",
            call_kind=call_kind.RECORD_EDGE,
            surface_kind=surface_kind.PROCESSING_JOB,
            surface_id="transform_run",
            locator_contract="source locator to output cell locator",
        ),
        entry(
            "backend/core/transforms/lineage/emitters.py::emit_transform_lineage::materialized_domain_event:1",
            call_kind=call_kind.MATERIALIZED_DOMAIN_EVENT,
            surface_kind=surface_kind.PROCESSING_JOB,
            surface_id="transform_run",
            locator_contract="transform output datatable",
            event_contract="materialization_event_payload",
        ),
        entry(
            "backend/core/transforms/lineage/emitters.py::emit_transform_lineage::record_edge:1",
            call_kind=call_kind.RECORD_EDGE,
            surface_kind=surface_kind.PROCESSING_JOB,
            surface_id="transform_run",
            locator_contract="input asset to output asset",
        ),
        entry(
            "backend/core/transforms/lineage/emitters.py::emit_transform_lineage::record_edge:2",
            call_kind=call_kind.RECORD_EDGE,
            surface_kind=surface_kind.PROCESSING_JOB,
            surface_id="transform_run",
            locator_contract="input asset to transform node",
        ),
        entry(
            "backend/core/transforms/lineage/emitters.py::emit_transform_lineage::record_edge:3",
            call_kind=call_kind.RECORD_EDGE,
            surface_kind=surface_kind.PROCESSING_JOB,
            surface_id="transform_run",
            locator_contract="transform node to output asset",
        ),
        entry(
            "backend/core/transforms/lineage/emitters.py::emit_transform_lineage::record_materialization:1",
            call_kind=call_kind.RECORD_MATERIALIZATION,
            surface_kind=surface_kind.PROCESSING_JOB,
            surface_id="transform_run",
            locator_contract="output asset materialization",
        ),
        entry(
            "backend/core/transforms/lineage/emitters.py::emit_transform_lineage::record_materialization:2",
            call_kind=call_kind.RECORD_MATERIALIZATION,
            surface_kind=surface_kind.PROCESSING_JOB,
            surface_id="transform_run",
            locator_contract="fallback output asset materialization",
        ),
        entry(
            "backend/core/network/projections/materialization.py::materialize_network_graph_projection::record_materialization:1",
            call_kind=call_kind.RECORD_MATERIALIZATION,
            surface_kind=surface_kind.PROCESSING_JOB,
            surface_id="network_graph_projection",
            locator_contract="network graph projection materialization",
        ),
        entry(
            "backend/core/workspace_materialization/document_workspace.py::materialize_document_workspace::materialized_domain_event:1",
            call_kind=call_kind.MATERIALIZED_DOMAIN_EVENT,
            surface_kind=surface_kind.PROCESSING_JOB,
            surface_id="document_workspace_materialize",
            locator_contract="workspace snapshot to document chunks trigger",
            event_contract="materialization_event_payload",
        ),
        entry(
            "backend/core/workspace_materialization/document_workspace.py::materialize_document_workspace::record_edge:1",
            call_kind=call_kind.RECORD_EDGE,
            surface_kind=surface_kind.PROCESSING_JOB,
            surface_id="document_workspace_materialize",
            locator_contract="workspace snapshot locator to new document locator",
        ),
        entry(
            "backend/core/workspace_materialization/document_workspace.py::materialize_document_workspace::record_edge:2",
            call_kind=call_kind.RECORD_EDGE,
            surface_kind=surface_kind.PROCESSING_JOB,
            surface_id="document_workspace_materialize",
            locator_contract="source document to edited document",
        ),
        entry(
            "backend/core/workspace_materialization/document_workspace.py::materialize_document_workspace::record_materialization:1",
            call_kind=call_kind.RECORD_MATERIALIZATION,
            surface_kind=surface_kind.PROCESSING_JOB,
            surface_id="document_workspace_materialize",
            locator_contract="new document materialization",
        ),
        entry(
            "backend/modules/asset_graph/assets/datatable.py::materialize_datatable::materialized_domain_event:1",
            call_kind=call_kind.MATERIALIZED_DOMAIN_EVENT,
            surface_kind=surface_kind.PROCESSING_JOB,
            surface_id="datatable",
            locator_contract="datatable metadata refresh",
            event_contract="materialization_event_payload",
        ),
        entry(
            "backend/modules/asset_graph/assets/document_chunks.py::_publish_chunks_materialized::materialized_domain_event:1",
            call_kind=call_kind.MATERIALIZED_DOMAIN_EVENT,
            surface_kind=surface_kind.PROCESSING_JOB,
            surface_id="document.chunks",
            locator_contract="document chunks ready trigger",
            event_contract="materialization_event_payload",
        ),
        entry(
            "backend/modules/asset_graph/assets/network_mapping.py::materialize_network_mapping::record_materialization:1",
            call_kind=call_kind.RECORD_MATERIALIZATION,
            surface_kind=surface_kind.PROCESSING_JOB,
            surface_id="network_mapping",
            locator_contract="mapping projection materialization",
        ),
        entry(
            "backend/modules/lineage/service/citations.py::record_citations::record_edge:1",
            call_kind=call_kind.RECORD_EDGE,
            surface_kind=surface_kind.PROCESSING_JOB,
            surface_id="manual_citation_write",
            locator_contract="central citation edge writer",
        ),
        entry(
            "backend/modules/ontology/tabular_mapping/materialization/provenance.py::write_tabular_entity_lineage::insert_asset_edges_bulk:1",
            call_kind=call_kind.INSERT_ASSET_EDGES_BULK,
            surface_kind=surface_kind.PROCESSING_JOB,
            surface_id="tabular_ontology",
            locator_contract="datatable row to entity",
        ),
        entry(
            "backend/modules/ontology/tabular_mapping/materialization/completion_events.py::_record_materialization_outputs::materialized_domain_event:1",
            call_kind=call_kind.MATERIALIZED_DOMAIN_EVENT,
            surface_kind=surface_kind.PROCESSING_JOB,
            surface_id="tabular_ontology",
            locator_contract="mapping materialization trigger",
            event_contract="materialization_event_payload",
        ),
        entry(
            "backend/modules/ontology/tabular_mapping/materialization/completion_events.py::_record_materialization_outputs::record_edge:1",
            call_kind=call_kind.RECORD_EDGE,
            surface_kind=surface_kind.PROCESSING_JOB,
            surface_id="tabular_ontology",
            locator_contract="datatable to ontology mapping materialization",
        ),
        entry(
            "backend/modules/ontology/tabular_mapping/materialization/completion_events.py::_record_materialization_outputs::record_materialization:1",
            call_kind=call_kind.RECORD_MATERIALIZATION,
            surface_kind=surface_kind.PROCESSING_JOB,
            surface_id="tabular_ontology",
            locator_contract="ontology mapping materialization",
        ),
        entry(
            "backend/modules/ontology/tabular_mapping/materialization/receipt_correction.py::_correct_scoped_receipt::record_materialization:1",
            call_kind=call_kind.RECORD_MATERIALIZATION,
            surface_kind=surface_kind.PROCESSING_JOB,
            surface_id="tabular_ontology",
            locator_contract="mapping receipt correction pinned to original receipt and event",
        ),
        entry(
            "backend/scripts/backfills/backfill_pipeline_audit.py::_backfill_entity_extraction::record_edge:1",
            call_kind=call_kind.RECORD_EDGE,
            surface_kind=surface_kind.PROCESSING_JOB,
            surface_id="entities",
            locator_contract="backfilled document to entity lineage",
        ),
        entry(
            "backend/workers/documents/events.py::announce_documents_ingested::materialized_domain_event:1",
            call_kind=call_kind.MATERIALIZED_DOMAIN_EVENT,
            surface_kind=surface_kind.PROCESSING_JOB,
            surface_id="connector_sync",
            locator_contract="ingested document chunks trigger",
            event_contract="materialization_event_payload",
        ),
        entry(
            "backend/scripts/seeds/seed_search_benchmark.py::SearchBenchmarkSeeder.ensure_entities::record_edge:1",
            call_kind=call_kind.RECORD_EDGE,
            surface_kind=surface_kind.PROCESSING_JOB,
            surface_id="entities",
            locator_contract="document-level benchmark fixture lineage to seeded entity",
        ),
        entry(
            "backend/scripts/seeds/seed_operational_profile_demo.py::_ensure_video_file::record_citations:1",
            call_kind=call_kind.RECORD_CITATIONS,
            surface_kind=surface_kind.PROCESSING_JOB,
            surface_id="manual_citation_write",
            locator_contract="seeded video file evidence to entity media property locator",
        ),
        entry(
            "backend/scripts/seeds/seed_operational_profile_demo.py::seed_operational_profile::record_citations:1",
            call_kind=call_kind.RECORD_CITATIONS,
            surface_kind=surface_kind.PROCESSING_JOB,
            surface_id="manual_citation_write",
            locator_contract="seeded image file evidence to entity media property locator",
        ),
    )
