"""Schema for opening a workbench tab."""

from backend.models.communications.conversations import WORKSPACE_KINDS

OPEN_WORKSPACE_TAB_SCHEMA = {
    "name": "open_workspace_tab",
    "description": (
        "Open a workspace as a tab in this conversation. If "
        "workspace_id is omitted, creates a fresh blank workspace "
        "of the given kind, except ontology: it opens the project's "
        "one Data Map and does not create an asset. Idempotent: reopening a workspace "
        "that's already a tab returns the existing tab unchanged "
        "(except set_active still applies). Sets active_tab_id "
        "by default so subsequent control_* tools target it."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "workspace_kind": {
                "type": "string",
                "enum": list(WORKSPACE_KINDS),
                "description": "Workspace kind to open or create.",
            },
            "workspace_id": {
                "type": "string",
                "description": (
                    "UUID of an existing workspace. Omit to create "
                    "a new blank workspace of this kind. For ontology, omit to open "
                    "the project Data Map; its identity is the project UUID."
                ),
            },
            "label": {
                "type": "string",
                "description": (
                    "Optional initial name for the new workspace "
                    "(only used when workspace_id is omitted). Ignored for ontology; "
                    "it does not rename Data Map."
                ),
            },
            "set_active": {
                "type": "boolean",
                "description": (
                    "If true (default), make this the active tab "
                    "so subsequent control tools target it."
                ),
            },
        },
        "required": ["workspace_kind"],
    },
}
