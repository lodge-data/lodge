"""Workspace capability registry data and lookups."""

from __future__ import annotations

from backend.core.agent.workspace_capabilities.contracts import WorkspaceCapability
from backend.core.agent.workspace_capabilities.definitions.app import APP_WORKSPACE_CAPABILITY
from backend.core.agent.workspace_capabilities.definitions.ontology import (
    ONTOLOGY_WORKSPACE_CAPABILITY,
)
from backend.core.agent.workspace_capabilities.definitions.workflow_automation import (
    WORKFLOW_AUTOMATION_CAPABILITY,
)
from backend.core.agent.workspace_capabilities.factories import (
    _create_default_document_workspace,
    _create_default_network,
    _create_default_spreadsheet,
)
from backend.core.agent.workspace_capabilities.summaries import (
    _summarize_document_workspace,
    _summarize_network,
    _summarize_spreadsheet,
    _summarize_transform,
)

_CAPABILITIES: tuple[WorkspaceCapability, ...] = (
    APP_WORKSPACE_CAPABILITY,
    WorkspaceCapability(
        workspace_type="video",
        workspace_kind="video",
        label="Video Workspace",
        query_tool_names=("query_video_workspace",),
        control_tool_names=("control_video_workspace",),
        context_keys=("workspace_id", "video_id", "current_time_seconds"),
        query_guidance=(
            "Use query_video_workspace to read the complete transcript and every "
            "time-addressed annotation before reasoning about the video."
        ),
        control_guidance=(
            "Use control_video_workspace to replace transcript text or add, update, "
            "and remove annotations tied to exact video time ranges."
        ),
        command_shape=(
            "replace_transcript takes transcript_text; upsert_annotation takes an "
            "annotation with id, start_seconds, optional end_seconds, label, and note; "
            "remove_annotation takes annotation_id."
        ),
        completion_guidance=(
            "Confirm the returned transcript length or annotation count before claiming "
            "the workspace changed."
        ),
        cautions=(
            "Do not claim to have watched frames or heard audio from transcript or notes alone.",
        ),
        test_marker=(
            "backend/tests/contracts/agent/test_workspace_capability_contract.py"
            "::test_registry_contract"
        ),
        summarize=lambda state: (
            f"video={state.get('video_id')}"
            if isinstance(state, dict) and state.get("video_id")
            else "video workspace"
        ),
    ),
    WorkspaceCapability(
        workspace_type="model_studio",
        workspace_kind="model_studio",
        label="Model Workspace",
        query_tool_names=(),
        control_tool_names=("infer_model",),
        context_keys=(
            "workspace_id",
            "selected_model_id",
            "creating",
            "active_section",
        ),
        query_guidance=(
            "Use project asset and lineage tools to inspect governed models, their "
            "training data, versions, evaluations, cards, releases, and deployments."
        ),
        control_guidance=(
            "Use infer_model to run a ready deployment under the project's normal "
            "quota, cost, permission, idempotency, and evidence controls."
        ),
        command_shape=(
            "infer_model requires deployment_id, idempotency_key, and complete input rows."
        ),
        completion_guidance=(
            "Only claim inference succeeded after infer_model returns governed output evidence."
        ),
        cautions=("Do not bypass model release, deployment, quota, or compute-admission gates.",),
        test_marker=(
            "backend/tests/contracts/agent/test_workspace_capability_contract.py"
            "::test_registry_contract"
        ),
        summarize=lambda state: (
            f"model={state.get('selected_model_id')}"
            if isinstance(state, dict) and state.get("selected_model_id")
            else "project model portfolio"
        ),
    ),
    WorkspaceCapability(
        workspace_type="network",
        workspace_kind="network",
        label="Network Analysis",
        query_tool_names=(
            "query_network_workspace",
            "query_project_sql",
            "query_network_mapping",
            "query_ontology",
            "traverse_ontology",
        ),
        control_tool_names=("control_network_workspace", "network_mapping_control"),
        context_keys=(
            "workspace_id",
            "panes",
            "active_pane_index",
            "source",
            "graphs",
            "center_entity_id",
            "selected_entity_id",
            "entity_types",
            "relationship_types",
            "search_query",
            "situation",
        ),
        query_guidance=(
            "Use query_network_workspace for live panel state, query_project_sql "
            "for aggregate graph/table calculations over curated relations, "
            "traverse_ontology for bounded multi-hop dependency chains and "
            "workspace-ready subgraphs, and query_ontology or query_network_mapping "
            "when semantic ids or mapping metadata are needed. "
            "For prominent neighborhoods, hubs, dense regions, central nodes, or "
            "paths, query graph_nodes/graph_edges first and choose candidates with "
            "degree > 0, ordered by pagerank, degree, betweenness, or an explicit "
            "edge-count calculation."
        ),
        control_guidance=(
            "Use control_network_workspace for live network UI changes: focus, "
            "center, filter, add/close panes, select/search/hide nodes, show or "
            "clear highlighted paths, highlight arbitrary important nodes, "
            "toggle path-only view, recompute layout, "
            "set the geographic camera and replay window, collapse its timeline, "
            "switch point/cluster/heat rendering, toggle labels or imagery, manage "
            "editable regions and annotations, create/update/resolve the active situation, "
            "open its investigation overlay, publish, cite, export, reset one pane, "
            "or reset all panes. Durable shared regions must be authored as ontology "
            "geofences; pane annotations and drawn_zones are investigation state. "
            "For path highlighting, calculate or verify the path with traverse_ontology "
            "first, then send an explicit visual command. When the user asks to "
            "highlight nodes they should know about, use highlight_nodes with every "
            "important node id; do not squeeze unrelated neighbors into one fake "
            "highlight_path. When SQL identifies neighbors or relationships that "
            "must be added to the current graph, send include_subgraph with the "
            "center node, neighbor nodes, and connecting edges; highlighting ids "
            "alone will not show nodes outside the current graph window. For "
            "neighborhood requests, "
            "set center_entity_id to a graph_nodes.entity_id that has nonzero degree, "
            "use hops 2-3 and a max_nodes large enough to show the neighborhood, then "
            "verify the pane state; if it still has one node or zero edges, pick "
            "another verified candidate instead of claiming success."
        ),
        command_shape=(
            "control_network_workspace accepts pane_index, action, center_entity_id, "
            "select_entity_id, search_query, hide_node_id, clear_hidden, "
            "entity_types, relationship_types, mapping_filters, source_spec, find_path_from, "
            "find_path_to, highlight_path, highlight_nodes, include_subgraph, path_only, "
            "clear_path, clear_highlights, recompute_projection, "
            "geo_camera, geo_temporal, geo_timeline_collapsed, geo_map_mode, geo_region_level, "
            "geo_region_entity_type, "
            "geo_region_counts, "
            "geo_show_labels, geo_show_imagery, "
            "geo_overlays (deployment or project raster overlay keys), geo_basemap_style, "
            "geo_place_labels, "
            "geo_place_label_size, geo_space_time_search, drawn_zones, "
            "geo_annotations, "
            "situation, open_investigation, "
            "show_filters_panel, open_publish, open_citation_dialog, "
            "export_bundle, reset, and reset_all."
        ),
        completion_guidance="After a network control call succeeds, treat the UI as updated.",
        cautions=("Do not call a generic workspace-control tool for network actions.",),
        test_marker=(
            "backend/tests/contracts/agent/test_workspace_capability_contract.py"
            "::test_registry_contract"
        ),
        summarize=_summarize_network,
        create_default_workspace=_create_default_network,
    ),
    WorkspaceCapability(
        workspace_type="document_workspace",
        workspace_kind="document_workspace",
        label="Document Workspace",
        query_tool_names=(),
        control_tool_names=("control_document_workspace",),
        context_keys=(
            "workspace_id",
            "workspaceId",
            "source_document_id",
            "active_tab",
        ),
        query_guidance=(
            "Use control_document_workspace read-only actions such as list, open, "
            "read_text, list_versions, read_version, and list_comments to inspect "
            "document workspaces."
        ),
        control_guidance=(
            "Use control_document_workspace only for editable document workspace "
            "tasks: fork a source document, inspect native DOCX packages, perform "
            "native replacements, render-check outputs, replace/append text, "
            "checkpoint, restore, or manage comments. For styled DOCX templates "
            "or prior-output examples, use native_inspect -> native_replace or "
            "surgical edits -> render_check instead of flattening the file to "
            "Markdown. Make content changes before opening the workspace pane in "
            "Collabora because an active Collabora editing session blocks agent edits."
        ),
        command_shape=(
            "control_document_workspace actions target workspace_id or source_document_id; "
            "source corpus documents are immutable and must be forked before editing; "
            "native_replace takes replacements=[{find_text, replace_with}]."
        ),
        completion_guidance="Confirm edits or checkpoints from the tool result before summarizing.",
        cautions=(
            "Do not use document workspace controls for transform source, transform runs, "
            "network panes, or spreadsheet cells.",
        ),
        test_marker=(
            "backend/tests/contracts/agent/test_workspace_capability_contract.py"
            "::test_registry_contract"
        ),
        summarize=_summarize_document_workspace,
        create_default_workspace=_create_default_document_workspace,
    ),
    WorkspaceCapability(
        workspace_type="transform",
        workspace_kind="transform",
        label="Transform",
        query_tool_names=("query_transform_workspace",),
        control_tool_names=("control_transform_workspace",),
        context_keys=(
            "workspace_id",
            "transform_id",
            "active_tab",
            "transform_name",
            "transform_kind",
            "version",
            "output_asset_kind",
            "output_asset_id",
        ),
        query_guidance=(
            "Use query_transform_workspace to list transforms, inspect metadata, "
            "read saved source, summarize usage, and browse versions without mutation."
        ),
        control_guidance=(
            "Use control_transform_workspace for transform workspace actions: create, "
            "open, read_source, replace_source, append_source, run, schedule, "
            "update_inputs, list_versions, and read_version."
        ),
        command_shape=(
            "Transform UI commands open workspace_type=transform with transform_id. "
            "create accepts display_name, kind, source, inputs, schedule_cron, "
            "and open; replace_source and append_source edit saved source and "
            "may also carry inputs for an atomic source+input update; "
            "update_inputs edits Transform.inputs; run materializes output; "
            "schedule sets schedule_cron and "
            "auto_rerun_on_upstream."
        ),
        completion_guidance=(
            "Only claim materialization succeeded after run returns row_count and "
            "output_datatable_id."
        ),
        cautions=(
            "Never use document or network controls to edit or run a transform.",
            "A source edit may require the active editor pane to reload before the user "
            "sees the new collaborative document state.",
        ),
        test_marker=(
            "backend/tests/contracts/agent/test_workspace_capability_contract.py"
            "::test_registry_contract"
        ),
        summarize=_summarize_transform,
    ),
    WorkspaceCapability(
        workspace_type="spreadsheet",
        workspace_kind="spreadsheet",
        label="Spreadsheet",
        query_tool_names=("query_spreadsheet_workspace",),
        control_tool_names=("control_spreadsheet_workspace",),
        context_keys=(
            "workspace_id",
            "workspaceId",
            "active_sheet_id",
            "activeSheetId",
            "selection",
            "data_source_id",
            "dataSourceId",
            "source_document_id",
            "sourceDocumentId",
        ),
        query_guidance=(
            "Use query_spreadsheet_workspace with action='list' to see "
            "spreadsheets in the project, action='read' for one workspace's "
            "metadata, or action='read_state' to inspect the workbook's "
            "cellData (truncated to a preview). For structured workbook "
            "inspection use list_sheets, read_range, read_formulas, "
            "read_styles, read_charts, or read_analysis_summary. The bound "
            "DataTable id is exposed as data_source_id and the source Document "
            "id for full-workbook imports is exposed as source_document_id. "
            "Use lineage to distinguish source evidence, normalized DataTables, "
            "and editable workspace state before citing or editing."
        ),
        control_guidance=(
            "Use control_spreadsheet_workspace to mutate workbook state. "
            "Supported actions include create_sheet, rename_sheet, "
            "write_range, set_formulas with cached_values, format_range, "
            "sort_range, set_filter, set_data_validation, "
            "set_conditional_formatting, create_pivot_sheet, create_chart, "
            "and add_technical_indicators. Use action='materialize' to write "
            "the first sheet back to its bound DataTable as a transaction. "
            "Materialize rejects blank and document-backed workspaces; only "
            "datatable-backed workspaces write back to DataTable transactions."
        ),
        command_shape=(
            "control_spreadsheet_workspace requires workspace_id (or rely "
            "on context's fallback). Most actions accept sheet_id plus an "
            "action-specific payload directly or under 'input'. Legacy "
            "write_cells still accepts a Univer-shaped 'patch' object keyed "
            "by sheet_id; materialize takes no extra args."
        ),
        completion_guidance=(
            "After workbook actions, the workbook state is updated but no "
            "transaction is recorded yet — the operator (or the agent) must "
            "call materialize to land the changes on the bound DataTable. "
            "Confirm materialize succeeded by reading the returned "
            "transaction_id."
        ),
        cautions=(
            "Do not edit a bound DataTable's rows directly through "
            "exec_project_sql — go through workbook actions + materialize so "
            "the change lands as a transaction with provenance.",
            "Workbook actions against a blank or document-backed workspace stay "
            "in workbook state; materialize rejects until the workspace is "
            "bound to a DataTable.",
            "Do not satisfy requests to set up live, recurring, scheduled, "
            "streaming, connector-backed, alerting, or monitoring workflows by "
            "editing spreadsheet state alone. Use Pipeline first; a "
            "spreadsheet may be a downstream output or review surface only "
            "after the governed workflow exists.",
        ),
        test_marker=(
            "backend/tests/contracts/agent/test_workspace_capability_contract.py"
            "::test_registry_contract"
        ),
        summarize=_summarize_spreadsheet,
        create_default_workspace=_create_default_spreadsheet,
    ),
    ONTOLOGY_WORKSPACE_CAPABILITY,
    WORKFLOW_AUTOMATION_CAPABILITY,
)

__all__ = ["_CAPABILITIES"]
