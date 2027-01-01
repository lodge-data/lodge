"""Reviewed domain authority for model-facing tools; unknown tools deny access."""

from backend.core.agent.contracts import Tool

# Requirements are conjunctive. Mixed-action tools still enforce each action's
# authority themselves; this table controls discovery and generic dispatch.
TOOL_DOMAIN_CAPABILITIES: dict[str, frozenset[str]] = {}


def _require(names: str, *capabilities: str) -> None:
    for name in names.split():
        TOOL_DOMAIN_CAPABILITIES[name] = frozenset(capabilities)


_require("query_ontology traverse_ontology query_network_workspace", "ontology.data.read")
_require("query_project_sql", "ontology.data.read")
_require(
    "search_documents get_chunk_context verify_document_quote search_document_workspaces",
    "asset.read.content",
)
_require(
    "list_documents list_asset_avatars get_corpus_profile trace_lineage "
    "read_workspace_state open_workspace_tab close_workspace_tab "
    "switch_active_workspace tool_search",
    "asset.read.metadata",
)
_require("search_project_assets", "asset.read.metadata", "asset.read.content")
_require("get_project_overview", "asset.read.metadata", "ontology.data.read")
_require("query_ontology_workspace", "ontology.schema.read")
_require("query_app_workspace", "app.read")
_require("infer_model", "model.infer")
_require("query_transform_workspace", "asset.read.content")
_require(
    "query_spreadsheet_workspace query_video_workspace query_publications", "asset.read.content"
)
_require("query_network_mapping", "ontology.data.read", "asset.read.content")
_require("query_workflow_automation", "pipeline.read")
_require("list_spatial_models inspect_spatial_model", "ontology.data.read", "asset.read.content")
_require("get_resolution_name_rule_report", "ontology.identity_resolution.read")
_require("apply_resolution_name_rules", "ontology.identity_resolution.configure")
_require("control_project_branch", "branch.read")
_require("ask_user", "agent.use")
# Each action also checks the person's access.rules.* or access.check tenant
# capability itself, and the tool can only draft: a person approves in Lodge.
_require("manage_record_access", "agent.use")
_require("control_ontology_operation report_operation_result", "operation.run.read")
_require("propose_ontology_operation", "operation.run.propose")
_require(
    "attach_entity_sources extract_entity_source_facts materialize_ontology_records "
    "correct_ontology_records refine_spatial_reconstruction",
    "ontology.data.write",
)
_require("control_ontology_workspace load_records", "ontology.schema.write")
_require("control_app_workspace", "app.write")
_require("control_transform_workspace", "transform.write")
_require("control_workflow_automation", "pipeline.automation.manage")
_require(
    "control_network_workspace network_mapping_control update_network_workspace",
    "ontology.data.read",
    "asset.write.content",
)
_require(
    "manage_project_assets materialize_artifact set_asset_avatar "
    "build_workspace_asset stage_spatial_model_source control_document_workspace "
    "control_spreadsheet_workspace control_video_workspace control_publication",
    "asset.write.content",
)
_require("run_python exec_project_sql", "asset.read.content", "asset.write.content")
_require(
    "web_search firecrawl_search firecrawl_map firecrawl_scrape firecrawl_extract "
    "read_reddit_thread inspect_web_image",
    "agent.web.use",
)


def domain_allows(tool: Tool, capabilities: frozenset[str]) -> bool:
    if tool.name() == "query_project_sql":
        return bool({"ontology.data.read", "asset.read.content"} & capabilities)
    if tool.name() == "control_ontology_workspace":
        # Mixed-action discovery; each action still checks its own domain authority.
        return bool({"ontology.schema.write", "model.write"} & capabilities)
    required = TOOL_DOMAIN_CAPABILITIES.get(tool.name())
    if required is not None:
        return required <= capabilities
    return False
