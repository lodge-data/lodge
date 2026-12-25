"""Connector, search, research, data, graph, workspace, and transform routers."""

from __future__ import annotations

from fastapi import APIRouter

from backend.api.app_templates import router as app_template_router
from backend.api.assets.search import router as asset_search_router
from backend.api.benchmarks import router as benchmark_router
from backend.api.connectors.account_credentials import (
    router as connector_account_credentials_router,
)
from backend.api.connectors.account_paths import router as connector_account_paths_router
from backend.api.connectors.account_resources import router as connector_account_resources_router
from backend.api.connectors.accounts import router as connector_accounts_router
from backend.api.connectors.oauth import router as connectors_oauth_router
from backend.api.connectors.oauth_apps import router as connectors_oauth_apps_router
from backend.api.connectors.oauth_start import router as connector_oauth_start_router
from backend.api.connectors.router import router as connectors_router
from backend.api.connectors.types import router as connector_types_router
from backend.api.data_tables import branches_router as data_table_branches_router
from backend.api.data_tables import checkouts_router as data_table_checkouts_router
from backend.api.machine_intake import router as machine_intake_router
from backend.api.modeling import admin_router as model_compute_admin_router
from backend.api.modeling import capacity_router as model_compute_capacity_router
from backend.api.modeling import card_router as model_card_router
from backend.api.modeling import publication_router as model_publication_router
from backend.api.modeling import qualification_router as model_qualification_router
from backend.api.modeling import router as modeling_router
from backend.api.modeling import run_log_router as model_run_log_router
from backend.api.modeling import runner_admin_router as model_runner_admin_router
from backend.api.modeling import runner_install_router as model_runner_install_router
from backend.api.modeling import runner_router as model_runner_router
from backend.api.modeling import runtime_admin_router as model_runtime_admin_router
from backend.api.modeling import runtime_router as model_runtime_router
from backend.api.modeling import serving_admin_router as model_serving_admin_router
from backend.api.modeling import serving_router as model_serving_router
from backend.api.modeling import source_router as model_source_router
from backend.api.modeling import studio_router as model_studio_router
from backend.api.modeling import tracking_router as model_tracking_router
from backend.api.modeling import version_router as model_version_router
from backend.api.network.mapping import router as network_mapping_router
from backend.api.network.router import router as network_router
from backend.api.network.workspaces import router as network_workspace_router
from backend.api.ontology import router as ontology_router
from backend.api.platform.firecrawl import router as firecrawl_config_router
from backend.api.projects.ontology import router as project_ontology_router
from backend.api.realtime import router as realtime_router
from backend.api.research.router import router as research_router
from backend.api.search import router as search_router
from backend.api.search.clicks import router as search_clicks_router
from backend.api.search.saved import router as saved_searches_router
from backend.api.spreadsheet_workspace import router as spreadsheet_workspace_router
from backend.api.tables import router as tables_router
from backend.api.tabular_ontology import router as tabular_ontology_router
from backend.api.transform_tests import router as transform_tests_router
from backend.api.transforms import filter_spec_router as transform_filter_spec_router
from backend.api.transforms import graph_router as transform_graph_router
from backend.api.transforms import router as transforms_router
from backend.api.transforms.approvals import router as transform_approvals_router
from backend.api.transforms.templates import router as transform_templates_router
from backend.api.video import router as video_router
from backend.api.workspaces.app import router as app_workspace_router
from backend.api.workspaces.app_capabilities import router as app_capability_router
from backend.api.workspaces.app_files import router as app_file_router
from backend.api.workspaces.app_ide_sessions import router as app_ide_session_router
from backend.api.workspaces.materialization import router as workspace_materialization_router
from backend.api.workspaces.ontology import router as ontology_workspace_router
from backend.api.workspaces.ontology_operate import router as ontology_operate_router
from backend.api.workspaces.snapshots import router as workspace_snapshots_router
from backend.api.workspaces.thumbnails import router as workspace_thumbnails_router


def routers() -> tuple[APIRouter, ...]:
    return (
        connector_types_router,
        connector_accounts_router,
        connector_account_credentials_router,
        connector_account_resources_router,
        connector_account_paths_router,
        connector_oauth_start_router,
        connectors_router,
        connectors_oauth_router,
        connectors_oauth_apps_router,
        machine_intake_router,
        search_router,
        asset_search_router,
        benchmark_router,
        saved_searches_router,
        search_clicks_router,
        research_router,
        realtime_router,
        tables_router,
        tabular_ontology_router,
        data_table_branches_router,
        data_table_checkouts_router,
        transforms_router,
        transform_filter_spec_router,
        transform_graph_router,
        transform_templates_router,
        transform_tests_router,
        transform_approvals_router,
        ontology_router,
        project_ontology_router,
        network_router,
        network_mapping_router,
        network_workspace_router,
        modeling_router,
        model_publication_router,
        model_qualification_router,
        model_runtime_router,
        model_card_router,
        model_compute_capacity_router,
        model_compute_admin_router,
        model_runner_admin_router,
        model_runner_install_router,
        model_runner_router,
        model_version_router,
        model_run_log_router,
        model_source_router,
        model_runtime_admin_router,
        model_serving_router,
        model_studio_router,
        model_tracking_router,
        model_serving_admin_router,
        spreadsheet_workspace_router,
        ontology_workspace_router,
        ontology_operate_router,
        app_workspace_router,
        app_template_router,
        app_capability_router,
        app_file_router,
        app_ide_session_router,
        firecrawl_config_router,
        workspace_materialization_router,
        workspace_snapshots_router,
        workspace_thumbnails_router,
        video_router,
    )
