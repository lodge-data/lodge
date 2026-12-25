"""Admin and operator routers that must keep their historical mount order."""

from __future__ import annotations

from fastapi import APIRouter

from backend.api.admin import router as admin_router
from backend.api.admin.audit import router as admin_audit_router
from backend.api.admin.audit.chain import router as admin_audit_chain_router
from backend.api.admin.communications.alert_channels import router as admin_alert_channels_router
from backend.api.admin.communications.broadcast import router as admin_broadcast_router
from backend.api.admin.data_assets.glossary import router as admin_glossary_router
from backend.api.admin.data_assets.health import router as admin_asset_health_router
from backend.api.admin.data_assets.search import router as admin_search_router
from backend.api.admin.data_assets.storage import router as admin_storage_router
from backend.api.admin.data_assets.tables import router as admin_tables_router
from backend.api.admin.data_assets.transforms_usage import router as admin_transforms_usage_router
from backend.api.admin.data_exports import download_router as data_export_download_router
from backend.api.admin.data_exports import router as data_exports_router
from backend.api.admin.email_delivery import router as email_delivery_self_router
from backend.api.admin.governance.deidentify import router as admin_deidentify_router
from backend.api.admin.governance.incident_response import router as admin_incident_response_router
from backend.api.admin.integrations.datahub import router as admin_datahub_router
from backend.api.admin.integrations.openlineage import router as admin_openlineage_router
from backend.api.admin.integrations.openmetadata import router as admin_openmetadata_router
from backend.api.admin.ontology.edge_types import router as admin_edge_types_router
from backend.api.admin.ontology.identity_namespaces import (
    router as admin_identity_namespaces_router,
)
from backend.api.admin.ontology.relationship_types import router as admin_relationship_types_router
from backend.api.admin.operations.health import router as admin_health_router
from backend.api.admin.operations.profiling import router as admin_profiling_router
from backend.api.admin.operations.scheduled import router as admin_scheduled_router
from backend.api.admin.operations.sessions import router as admin_sessions_router
from backend.api.admin.operations.slo import router as admin_slo_router
from backend.api.admin.operations.synthetic_probes import router as admin_synthetic_probes_router
from backend.api.admin.operations.traces import router as admin_traces_router
from backend.api.admin.operations.usage import router as admin_usage_router
from backend.api.admin.platform.secrets import router as admin_secrets_router
from backend.api.admin.self_serve_referrals import router as admin_self_serve_referrals_router
from backend.api.admin.self_serve_signups import router as admin_self_serve_signups_router
from backend.api.admin.tenant_ai_funding import router as tenant_ai_funding_router
from backend.api.admin.tenant_ai_setup import router as tenant_ai_setup_router
from backend.api.admin.tenant_config import admin_router as tenant_config_admin_router
from backend.api.admin.tenant_config import self_router as tenant_config_self_router
from backend.api.admin.tenant_sms_funding import router as tenant_sms_funding_router
from backend.api.admin_access import router as admin_access_router
from backend.api.admin_assets.router import router as admin_assets_router
from backend.api.admin_backups import router as admin_backups_router
from backend.api.admin_compliance import router as admin_compliance_router
from backend.api.admin_connector_preview import router as admin_connector_preview_router
from backend.api.admin_dr import router as admin_dr_router
from backend.api.admin_engagements import router as admin_engagements_router
from backend.api.admin_entity.embedding_reconcile import (
    router as admin_entity_embedding_reconcile_router,
)
from backend.api.admin_entity.graph_revisions import router as admin_entity_graph_revisions_router
from backend.api.admin_entity.manual_merge import router as admin_entity_manual_merge_router
from backend.api.admin_entity.resolution import (
    decisions_router as admin_entity_resolution_decisions_router,
)
from backend.api.admin_entity.resolution_audit import router as admin_entity_resolution_audit_router
from backend.api.admin_entity.resolution_contracts import (
    router as admin_entity_resolution_contracts_router,
)
from backend.api.admin_entity.resolution_corrections import (
    router as admin_entity_resolution_corrections_router,
)
from backend.api.admin_entity.resolution_cross_project_retraction import (
    router as admin_entity_resolution_cross_project_retraction_router,
)
from backend.api.admin_entity.resolution_name_rules import (
    router as admin_entity_resolution_name_rules_router,
)
from backend.api.admin_entity.resolution_repairs import (
    router as admin_entity_resolution_repairs_router,
)
from backend.api.admin_entity.resolution_run_resume import (
    router as admin_entity_resolution_run_resume_router,
)
from backend.api.admin_entity.resolution_runs import router as admin_entity_resolution_runs_router
from backend.api.admin_entity.resolution_unrefreshed_proposals import (
    router as admin_entity_resolution_unrefreshed_proposals_router,
)
from backend.api.admin_entity.review_action_import import (
    router as admin_entity_review_action_import_router,
)
from backend.api.admin_entity.schema_refinement import (
    router as admin_entity_schema_refinement_router,
)
from backend.api.admin_entity.types import router as admin_entity_types_router
from backend.api.admin_guest_apps import router as admin_guest_apps_router
from backend.api.admin_guests import router as admin_guests_router
from backend.api.admin_ontology.autocomplete import router as admin_ontology_autocomplete_router
from backend.api.admin_ontology.completeness.router import (
    router as admin_ontology_completeness_router,
)
from backend.api.admin_ontology.extraction_batches.router import (
    router as admin_ontology_extraction_batches_router,
)
from backend.api.admin_ontology.extraction_reviews import (
    router as admin_ontology_extraction_reviews_router,
)
from backend.api.admin_ontology.fact_proposals import router as admin_ontology_fact_proposals_router
from backend.api.admin_ontology.live_status import router as admin_ontology_live_status_router
from backend.api.admin_ontology.migration import router as admin_ontology_migration_router
from backend.api.admin_ontology.owl import router as admin_ontology_owl_router
from backend.api.admin_ontology.projection_policies import (
    router as admin_ontology_projection_policies_router,
)
from backend.api.admin_ontology.projection_runs.router import (
    router as admin_ontology_projection_runs_router,
)
from backend.api.admin_ontology.property_values import (
    router as admin_ontology_property_values_router,
)
from backend.api.admin_ontology.raw_observations import (
    router as admin_ontology_raw_observations_router,
)
from backend.api.admin_ontology.snapshots import router as admin_ontology_snapshots_router
from backend.api.admin_quality.router import router as admin_quality_router
from backend.api.admin_realtime.router import router as admin_realtime_router
from backend.api.admin_retention import router as admin_retention_router
from backend.api.admin_retention.policies import router as admin_retention_policies_router
from backend.api.admin_roles import router as admin_roles_router
from backend.api.broadcast import router as broadcast_router
from backend.api.integrations.openlineage import admin_router as admin_openlineage_inbound_router
from backend.api.integrations.openlineage import ingest_router as openlineage_inbound_router
from backend.api.managed_pipelines.admin import router as admin_managed_pipelines_router


def routers() -> tuple[APIRouter, ...]:
    return (
        admin_connector_preview_router,
        admin_router,
        tenant_ai_setup_router,
        tenant_config_self_router,
        tenant_config_admin_router,
        tenant_ai_funding_router,
        tenant_sms_funding_router,
        data_exports_router,
        data_export_download_router,
        email_delivery_self_router,
        admin_backups_router,
        admin_audit_router,
        admin_audit_chain_router,
        admin_retention_router,
        admin_retention_policies_router,
        admin_usage_router,
        admin_transforms_usage_router,
        admin_scheduled_router,
        admin_search_router,
        admin_sessions_router,
        admin_slo_router,
        admin_synthetic_probes_router,
        admin_alert_channels_router,
        admin_secrets_router,
        admin_self_serve_signups_router,
        admin_self_serve_referrals_router,
        admin_incident_response_router,
        admin_broadcast_router,
        admin_compliance_router,
        admin_deidentify_router,
        admin_dr_router,
        admin_edge_types_router,
        admin_entity_resolution_audit_router,
        admin_entity_resolution_cross_project_retraction_router,
        admin_entity_resolution_decisions_router,
        admin_entity_resolution_corrections_router,
        admin_entity_review_action_import_router,
        admin_entity_resolution_contracts_router,
        admin_entity_resolution_name_rules_router,
        admin_entity_resolution_runs_router,
        admin_entity_resolution_run_resume_router,
        admin_entity_resolution_repairs_router,
        admin_entity_resolution_unrefreshed_proposals_router,
        admin_entity_embedding_reconcile_router,
        admin_entity_graph_revisions_router,
        admin_entity_manual_merge_router,
        admin_entity_types_router,
        admin_entity_schema_refinement_router,
        admin_identity_namespaces_router,
        admin_ontology_autocomplete_router,
        admin_ontology_completeness_router,
        admin_ontology_extraction_batches_router,
        admin_ontology_extraction_reviews_router,
        admin_ontology_fact_proposals_router,
        admin_ontology_live_status_router,
        admin_ontology_migration_router,
        admin_ontology_owl_router,
        admin_ontology_projection_policies_router,
        admin_ontology_projection_runs_router,
        admin_ontology_property_values_router,
        admin_ontology_raw_observations_router,
        admin_ontology_snapshots_router,
        admin_datahub_router,
        admin_openmetadata_router,
        admin_openlineage_router,
        admin_openlineage_inbound_router,
        openlineage_inbound_router,
        admin_relationship_types_router,
        admin_tables_router,
        admin_traces_router,
        admin_engagements_router,
        admin_managed_pipelines_router,
        broadcast_router,
        admin_health_router,
        admin_profiling_router,
        admin_asset_health_router,
        admin_assets_router,
        admin_storage_router,
        admin_realtime_router,
        admin_quality_router,
        admin_glossary_router,
        admin_access_router,
        admin_roles_router,
        admin_guests_router,
        admin_guest_apps_router,
    )
