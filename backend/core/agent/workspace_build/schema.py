"""Tool schema for the workspace build router."""

from backend.core.registry import all_workspace_modules


def build_workspace_asset_schema() -> dict:
    kinds = [module.workspace_kind for module in all_workspace_modules()]
    return {
        "name": "build_workspace_asset",
        "description": (
            "Build-mode router for Lodge assets, workspaces, and pipeline "
            "orchestration. Use list_capabilities to discover which "
            "workspace and project-level controls can be created, opened, "
            "materialized, scheduled, or wired to connector runs. Use "
            "list_workspaces to find existing live workspace ids by kind. "
            "Use open_workspace to open an existing workspace tab or create "
            "a default blank workspace when that kind supports it. Use "
            "invoke_control to call a registry-owned control by exact "
            "control_tool name and payload; workspace_kind may be omitted "
            "when the control_tool name is unique. Examples: "
            "control_transform_workspace creates/runs/schedules transforms; "
            "pipeline_connector_downstream_transform attaches a transform "
            "to run after a connector sync completes in an existing pipeline."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": [
                        "list_capabilities",
                        "list_workspaces",
                        "open_workspace",
                        "invoke_control",
                    ],
                },
                "workspace_kind": {
                    "type": "string",
                    "enum": kinds,
                    "description": (
                        "Workspace kind, such as transform, spreadsheet, "
                        "network, document_workspace, ontology, or "
                        "workflow_automation. "
                        "Required for list_workspaces/open_workspace. "
                        "For invoke_control, this can be omitted when "
                        "control_tool maps to exactly one workspace kind."
                    ),
                },
                "workspace_id": {
                    "type": "string",
                    "description": (
                        "Existing workspace UUID for open_workspace. "
                        "Omit only when creating a default blank "
                        "workspace for kinds that support default create."
                    ),
                },
                "capability_kind": {
                    "type": "string",
                    "description": (
                        "Project-level build capability kind for controls "
                        "that are not a workspace tab, for example pipeline."
                    ),
                },
                "limit": {
                    "type": "integer",
                    "description": "Maximum workspaces to return for list_workspaces.",
                },
                "label": {
                    "type": "string",
                    "description": (
                        "Optional initial label for default workspace "
                        "creation in open_workspace."
                    ),
                },
                "set_active": {
                    "type": "boolean",
                    "description": (
                        "Whether open_workspace should make the tab active. Defaults true."
                    ),
                },
                "activate_editor": {
                    "type": "boolean",
                    "description": (
                        "Document workspaces only: opt in to activating the "
                        "Collabora editor. Omit this before append_text, "
                        "replace_text, replace_text_at, native_replace, "
                        "or render_check so opening the "
                        "workspace cannot acquire an editor lock before "
                        "the agent write or QA loop lands."
                    ),
                },
                "control_tool": {
                    "type": "string",
                        "description": (
                            "Exact registry-owned control tool to invoke, "
                            "for example control_transform_workspace or "
                            "pipeline_connector_downstream_transform. Also accepts "
                            "an exact build control in list_capabilities."
                        ),
                },
                "payload": {
                    "type": "object",
                    "description": (
                        "Payload passed to the selected control tool. "
                        "Use list_capabilities first if you need the "
                        "command shape."
                    ),
                },
            },
            "required": ["action"],
        },
    }
