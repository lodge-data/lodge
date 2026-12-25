"""Frontend command bridge for the network workspace agent tool."""

from __future__ import annotations

from typing import Any

from backend.core.agent import permissions
from backend.core.agent.contracts import Tool
from backend.core.agent.network_workspace.node_size import NODE_SIZES
from backend.core.agent.network_workspace.situation import SCHEMA as SITUATION_SCHEMA
from backend.core.agent.network_workspace.situation import normalize as normalize_situation
from backend.core.agent.network_workspace.view_mode import normalize_view_mode
from backend.core.agent.permissions import ToolPreview
from backend.core.agent.tool_previews import control_preview


class ControlNetworkWorkspaceTool(Tool):
    """Control the active network workspace end-to-end.

    The chat panel can show up to four network panes side-by-side.
    Every pane has its own filters, selection, and visual settings.
    The agent can observe all of them via the workspace_context
    block in the prompt and drive any of them through this tool:
    lifecycle, per-pane operations, or workspace-wide commands.

    The tool result is ``render_hint: "workspace_command"``. The
    frontend reads every set field from the ``command`` dict and
    dispatches into the right pane handle.
    """

    def name(self) -> str:
        return "control_network_workspace"

    def schema(self) -> dict:
        return {
            "name": "control_network_workspace",
            "description": (
                "Drive the live network workspace the user is looking "
                "at. The panel may host up to 4 network panes at once "
                "(see workspace_context.panes for each pane's live "
                "state). Use ``pane_index`` to target a specific pane "
                "for per-pane fields; omit it to act on the active "
                "pane. Use ``action`` for pane lifecycle. Each pane "
                "renders the ontology as a relational graph, geographic "
                "map, or local spatial world (``view_mode``); physical "
                "views are only available for the ontology graph. Any number of fields can be "
                "combined in a single call."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "pane_index": {
                        "type": "integer",
                        "description": (
                            "Which pane to target for per-pane fields. "
                            "0-indexed into workspace_context.panes. "
                            "Defaults to the active pane."
                        ),
                    },
                    "action": {
                        "type": "string",
                        "enum": [
                            "add_pane",
                            "close_pane",
                            "set_source",
                            "set_active_pane",
                        ],
                        "description": (
                            "Pane lifecycle action. ``add_pane`` opens "
                            "a new pane with ``source_spec`` (max 4 "
                            "panes). ``close_pane`` removes the pane "
                            "at ``pane_index`` (min 1 pane remains). "
                            "``set_source`` swaps the pane at "
                            "``pane_index`` to ``source_spec``. "
                            "``set_active_pane`` sets which pane's "
                            "filters show in the shared sidebar."
                        ),
                    },
                    "source_spec": {
                        "type": "object",
                        "description": (
                            "Used with add_pane / set_source. "
                            "``{'kind':'ontology'}`` for the entity "
                            "graph, "
                            "``{'kind':'mapping','id':<uuid>,'name':<str>}`` "
                            "for a live dataset mapping, or "
                            "``{'kind':'publication','id':<uuid>,'name':<str>}`` "
                            "for a published snapshot."
                        ),
                        "properties": {
                            "kind": {
                                "type": "string",
                                "enum": ["ontology", "mapping", "publication"],
                            },
                            "id": {"type": "string"},
                            "name": {"type": "string"},
                            "view": {
                                "type": "string",
                                "enum": ["relational", "geographic", "spatial"],
                                "description": (
                                    "Open this pane straight into a view "
                                    "mode. Only meaningful with "
                                    "``kind: ontology``; ignored otherwise. "
                                    "Defaults to relational."
                                ),
                            },
                        },
                    },
                    "view_mode": {
                        "type": "string",
                        "enum": ["relational", "geographic", "spatial"],
                        "description": (
                            "Switch an EXISTING pane between relational, "
                            "geographic, and spatial projections. Per-pane. Only "
                            "the ontology graph has physical placement, so "
                            "a physical view on a mapping or publication pane "
                            "is refused. Combined with ``add_pane`` or "
                            "``set_source`` this is folded into "
                            "``source_spec.view`` so the new pane opens in "
                            "that mode directly."
                        ),
                    },
                    "geo_camera": {
                        "type": "object",
                        "description": (
                            "Set the geographic camera. Supply longitude, latitude, "
                            "zoom, pitch, and bearing together. Per-pane."
                        ),
                        "required": ["longitude", "latitude", "zoom", "pitch", "bearing"],
                        "properties": {
                            "longitude": {"type": "number", "minimum": -180, "maximum": 180},
                            "latitude": {"type": "number", "minimum": -90, "maximum": 90},
                            "zoom": {"type": "number", "minimum": 0, "maximum": 22},
                            "pitch": {"type": "number", "minimum": 0, "maximum": 85},
                            "bearing": {"type": "number", "minimum": -180, "maximum": 180},
                        },
                    },
                    "geo_temporal": {
                        "type": "object",
                        "description": (
                            "Set the map replay window and playhead using "
                            "startEpochSeconds, endEpochSeconds, and playheadEpochSeconds. "
                            "Per-pane."
                        ),
                    },
                    "geo_timeline_collapsed": {
                        "type": "boolean",
                        "description": "Collapse or expand the geographic timeline. Per-pane.",
                    },
                    "geo_map_mode": {
                        "type": "string",
                        "enum": ["points", "clusters", "heat", "regions"],
                        "description": (
                            "How the map draws entities: points (each one), clusters "
                            "(counted bubbles), heat (density surface) or regions "
                            "(countries or states filled by entity count). Per-pane."
                        ),
                    },
                    "geo_region_level": {
                        "type": "string",
                        "enum": ["auto", "mixed", "country", "state"],
                        "description": (
                            "Which boundaries the regions mode fills: auto follows the "
                            "zoom (countries when zoomed out, states when zoomed in); "
                            "mixed draws the countries holding most entities by their "
                            "states and the rest by country. Per-pane."
                        ),
                    },
                    "geo_region_entity_type": {
                        "type": ["string", "null"],
                        "description": (
                            "Key each region to the entity of this type that stands for "
                            "it (a country region to its country entity). The fills then "
                            "colour by that entity's color_property instead of by entity "
                            "count, and clicking a region selects the entity. Null keeps "
                            "the count map. Per-pane."
                        ),
                    },
                    "geo_region_counts": {
                        "type": "boolean",
                        "description": (
                            "In the regions mode, write each filled region's entity "
                            "count on it (default true). Per-pane."
                        ),
                    },
                    "geo_show_labels": {
                        "type": "boolean",
                        "description": "Show or hide geographic entity labels. Per-pane.",
                    },
                    "geo_overlays": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": (
                            "Raster overlays switched on in a geographic pane, by "
                            "id from the overlay catalogue: the deployment's (for "
                            "example 'radar') and the project's published images "
                            "(for example 'noise_contours'). An empty list "
                            "switches every overlay off. Per-pane."
                        ),
                    },
                    "geo_show_imagery": {
                        "type": "boolean",
                        "description": "Show or hide governed imagery overlays. Per-pane.",
                    },
                    "geo_basemap_style": {
                        "type": ["string", "null"],
                        "description": (
                            "Ground cartography by configured style name (for example "
                            "liberty, bright, positron, dark, fiord, as this deployment "
                            "configures them); null follows the app theme. Per-pane."
                        ),
                    },
                    "geo_place_labels": {
                        "type": "string",
                        "enum": ["hidden", "quiet", "normal"],
                        "description": (
                            "How the basemap's place names (countries, states, cities) "
                            "are drawn: hidden, quiet (dimmed behind the data, the "
                            "default) or normal (as published). Per-pane."
                        ),
                    },
                    "geo_place_label_size": {
                        "type": "string",
                        "enum": ["small", "normal", "large"],
                        "description": "Size of the basemap's place names. Per-pane.",
                    },
                    "geo_space_time_search": {
                        "type": ["object", "null"],
                        "description": (
                            "Reopen a saved complete space-time search in its drawn zone. "
                            "Provide run_id and zone_id. Per-pane."
                        ),
                        "required": ["run_id", "zone_id"],
                        "properties": {
                            "run_id": {"type": "string", "format": "uuid"},
                            "zone_id": {"type": "string", "minLength": 1, "maxLength": 128},
                        },
                    },
                    "drawn_zones": {
                        "type": "array",
                        "items": {"type": "object"},
                        "description": (
                            "Replace the pane's editable regions with complete DrawnPolygon "
                            "records. Use ontology geofences for durable shared zones. Per-pane."
                        ),
                    },
                    "geo_annotations": {
                        "type": "array",
                        "items": {"type": "object"},
                        "description": (
                            "Replace the pane's point, line, text, or polygon annotations. "
                            "Each record requires id, kind, label, geometry, and created_at. "
                            "Per-pane."
                        ),
                    },
                    "situation": SITUATION_SCHEMA,
                    "open_investigation": {
                        "type": "boolean",
                        "description": (
                            "Open or close the focused situation/checkpoint overlay. "
                            "Workspace-wide."
                        ),
                    },
                    "entity_types": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": (
                            "Filter an ontology pane to these entity "
                            "types only. [] to show all. Per-pane."
                        ),
                    },
                    "relationship_types": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": (
                            "Filter an ontology pane's edges to these "
                            "relationship types. [] to show all. Per-pane."
                        ),
                    },
                    "min_mention_count": {
                        "type": "integer",
                        "description": (
                            "Min mentions to include (ontology panes). Default 1. Per-pane."
                        ),
                    },
                    "max_nodes": {
                        "type": "integer",
                        "description": (
                            "Max nodes to display in an ontology pane. "
                            "10-5000, default 500. Per-pane."
                        ),
                    },
                    "center_entity_id": {
                        "anyOf": [
                            {"type": "string"},
                            {
                                "type": "array",
                                "items": {"type": "string"},
                                "maxItems": 32,
                            },
                        ],
                        "description": (
                            "Center an ontology pane on one entity's "
                            "ego-network, or pass an ARRAY of entity ids "
                            "(at most 32) to union several neighbourhoods "
                            "(multi-select scoping). 'null' clears. Per-pane. For "
                            "prominent/dense neighborhood requests, choose "
                            "ids from query_project_sql graph_nodes with "
                            "degree > 0; do not use a semantic search hit "
                            "unless graph SQL confirms it has visible edges."
                        ),
                    },
                    "hops": {
                        "type": "integer",
                        "description": ("Hops from center_entity_id (1-3, default 1). Per-pane."),
                    },
                    "mapping_filters": {
                        "type": "object",
                        "description": (
                            "Filter a mapping or publication pane. Keys "
                            "mirror the mapping's catalog (e.g. "
                            "``{'dept':['eng']}``). Per-pane."
                        ),
                    },
                    "node_size": {
                        "type": "string",
                        "enum": list(NODE_SIZES),
                        "description": (
                            "How nodes are sized. 'uniform' (the default) draws "
                            "every node the same size; 'connections' sizes by "
                            "relationship count (the pane's 'Size by connections' "
                            "toggle); the rest size by that graph metric. Per-pane."
                        ),
                    },
                    "color_mode": {
                        "type": "string",
                        "enum": ["entity_type", "community"],
                        "description": ("Node colouring in an ontology pane. Per-pane."),
                    },
                    "color_property": {
                        "type": ["string", "null"],
                        "description": (
                            "Colour nodes by this ontology property (any key the "
                            "colour legend offers, including time-series latest "
                            "values). Pass null (not an empty string) to return "
                            "to entity-type colouring. Per-pane."
                        ),
                    },
                    "property_filters": {
                        "type": ["object", "null"],
                        "description": (
                            "Typed property filters keyed by property name, the "
                            "same shape the workspace filter panel applies: "
                            '{"kind": "multi", "values": [...]} or '
                            '{"kind": "range"|"daterange", "min": ..., "max": ...}. '
                            "null clears them. Per-pane."
                        ),
                    },
                    "shape_mode": {
                        "type": "string",
                        "enum": ["none", "entity_type"],
                        "description": (
                            "Node shape mode for the target pane. "
                            "Per-pane (works for both ontology and mapping)."
                        ),
                    },
                    "select_entity_id": {
                        "type": "string",
                        "description": (
                            "Select this entity in the target ontology "
                            "pane - opens its detail panel. Per-pane."
                        ),
                    },
                    "find_path_from": {
                        "type": "string",
                        "description": (
                            "Source entity for shortest path in the target ontology pane. "
                            "Per-pane. Prefer query_project_sql to verify the path before "
                            "using this field."
                        ),
                    },
                    "find_path_to": {
                        "type": "string",
                        "description": (
                            "Target entity for shortest path in the target ontology pane. "
                            "Per-pane. Prefer query_project_sql to verify the path before "
                            "using this field."
                        ),
                    },
                    "search_query": {
                        "type": "string",
                        "description": ("Search nodes by label/id in the target pane. Per-pane."),
                    },
                    "hide_node_id": {
                        "type": "string",
                        "description": ("Hide this node in the target pane. Per-pane."),
                    },
                    "clear_hidden": {
                        "type": "boolean",
                        "description": ("Un-hide every node in the target pane. Per-pane."),
                    },
                    "clear_selection": {
                        "type": "boolean",
                        "description": ("Clear the selected node in the target pane. Per-pane."),
                    },
                    "path_only": {
                        "type": "boolean",
                        "description": (
                            "When a shortest path is highlighted, toggle whether the "
                            "ontology pane shows only that path or highlights it inside "
                            "the full graph. Per-pane."
                        ),
                    },
                    "highlight_path": {
                        "type": "object",
                        "description": (
                            "Overlay an already-computed path on the target ontology pane. "
                            "Use entity_ids as the ordered path. Include nodes/edges when "
                            "path_only should be available without a frontend path lookup."
                        ),
                        "properties": {
                            "entity_ids": {
                                "type": "array",
                                "items": {"type": "string"},
                            },
                            "nodes": {"type": "array", "items": {"type": "object"}},
                            "edges": {"type": "array", "items": {"type": "object"}},
                            "from_label": {"type": "string"},
                            "to_label": {"type": "string"},
                        },
                    },
                    "highlight_nodes": {
                        "type": "object",
                        "description": (
                            "Highlight an arbitrary set of important nodes in the target "
                            "pane without implying they form one ordered path. Include the "
                            "center node plus every important neighbor so visible edges "
                            "between highlighted nodes also stand out. Use this when the "
                            "user asks which nodes to know about."
                        ),
                        "properties": {
                            "entity_ids": {
                                "type": "array",
                                "items": {"type": "string"},
                            },
                            "label": {"type": "string"},
                        },
                    },
                    "include_subgraph": {
                        "type": "object",
                        "description": (
                            "Merge a small, already-computed subgraph into the target pane "
                            "so queried nodes and edges become visible in the current graph. "
                            "Use this after traverse_ontology or query_project_sql finds "
                            "specific neighbors or relationships that may be outside the "
                            "current graph window. "
                            "Provide nodes with id, label, and entity_type, plus edges with "
                            "source, target, and relationship_type. Use highlight_entity_ids "
                            "to make the included nodes stand out."
                        ),
                        "properties": {
                            "nodes": {
                                "type": "array",
                                "items": {"type": "object"},
                            },
                            "edges": {
                                "type": "array",
                                "items": {"type": "object"},
                            },
                            "highlight_entity_ids": {
                                "type": "array",
                                "items": {"type": "string"},
                            },
                            "label": {"type": "string"},
                        },
                    },
                    "clear_path": {
                        "type": "boolean",
                        "description": (
                            "Clear the highlighted shortest path in the target ontology pane. "
                            "Per-pane."
                        ),
                    },
                    "clear_highlights": {
                        "type": "boolean",
                        "description": (
                            "Clear arbitrary node highlights from highlight_nodes. Per-pane."
                        ),
                    },
                    "recompute_projection": {
                        "type": "boolean",
                        "description": (
                            "Re-run the layout/projection for the target ontology pane. Per-pane."
                        ),
                    },
                    "reset": {
                        "type": "boolean",
                        "description": (
                            "Reset the target pane's filters, selection, "
                            "search, and hidden nodes. Per-pane."
                        ),
                    },
                    "reset_all": {
                        "type": "boolean",
                        "description": (
                            "Collapse the entire workspace back to a "
                            "single ontology pane. Workspace-wide."
                        ),
                    },
                    "close": {
                        "type": "boolean",
                        "description": "Close the workspace panel.",
                    },
                    "open_workspace": {
                        "type": "string",
                        "enum": ["network", "chart", "table"],
                        "description": (
                            "Open a workspace type from a chat with "
                            "no workspace open yet. Combined with "
                            "other fields to open+configure at once."
                        ),
                    },
                    "show_filters_panel": {
                        "type": "boolean",
                        "description": (
                            "Open or close the shared filters sidebar for the network surface. "
                            "Workspace-wide."
                        ),
                    },
                    "open_publish": {
                        "type": "boolean",
                        "description": (
                            "Open the publish dialog for the current network workspace. "
                            "Workspace-wide."
                        ),
                    },
                    "open_citation_dialog": {
                        "type": "boolean",
                        "description": (
                            "Open the citation dialog for the current network workspace. "
                            "Workspace-wide."
                        ),
                    },
                    "export_bundle": {
                        "type": "boolean",
                        "description": (
                            "Download the lineage bundle for the current network workspace. "
                            "Workspace-wide."
                        ),
                    },
                },
            },
        }

    # Keys passed through from tool input to the frontend command.
    # Must stay in sync with the schema properties above.
    _PASSTHROUGH_KEYS: tuple[str, ...] = (
        "pane_index",
        "action",
        "source_spec",
        "view_mode",
        "geo_camera",
        "geo_temporal",
        "geo_timeline_collapsed",
        "geo_map_mode",
        "geo_region_level",
        "geo_region_entity_type",
        "geo_region_counts",
        "geo_show_labels",
        "geo_show_imagery",
        "geo_overlays",
        "geo_basemap_style",
        "geo_place_labels",
        "geo_place_label_size",
        "geo_space_time_search",
        "drawn_zones",
        "geo_annotations",
        "situation",
        "open_investigation",
        "entity_types",
        "relationship_types",
        "min_mention_count",
        "max_nodes",
        "center_entity_id",
        "hops",
        "mapping_filters",
        "node_size",
        "color_mode",
        "color_property",
        "property_filters",
        "shape_mode",
        "select_entity_id",
        "find_path_from",
        "find_path_to",
        "search_query",
        "hide_node_id",
        "clear_hidden",
        "clear_selection",
        "path_only",
        "highlight_path",
        "highlight_nodes",
        "include_subgraph",
        "clear_path",
        "clear_highlights",
        "recompute_projection",
        "reset",
        "reset_all",
        "close",
        "open_workspace",
        "show_filters_panel",
        "open_publish",
        "open_citation_dialog",
        "export_bundle",
    )

    async def execute(self, tool_input: dict) -> Any:
        command: dict[str, Any] = {}
        for key in self._PASSTHROUGH_KEYS:
            if key in tool_input:
                command[key] = tool_input[key]

        # Normalize the "null" string the model sends to actual None. For the
        # region key, a literal type named "null" keys nothing and would blank
        # every fill instead of falling back to counts.
        for nullable_key in ("center_entity_id", "geo_region_entity_type"):
            if command.get(nullable_key) == "null":
                command[nullable_key] = None

        if "situation" in command:
            situation, situation_error = normalize_situation(command["situation"])
            if situation_error is not None:
                return {"error": situation_error}
            command["situation"] = situation

        error = normalize_view_mode(command)
        if error is not None:
            return {"error": error}

        if not command:
            return {"error": "No parameters provided"}

        return {
            "render_hint": "workspace_command",
            "command": command,
        }

    def mutation_kind(self, tool_input: dict[str, Any]) -> str:
        # Gated, but deliberately ``unclassified`` rather than a named write
        # kind. A named kind also obliges the provenance contract in the loop,
        # and these tools do not emit lineage markers -- naming them turned
        # every call into a hard rejection. Classifying them properly means
        # teaching them provenance first; until then they prompt, which is
        # the protection that was actually wanted.
        return permissions.UNCLASSIFIED

    def preview(self, tool_input: dict[str, Any]) -> ToolPreview | None:
        return control_preview(
            tool_input,
            workspace_kind="network_workspace",
            mutation_kind=self.mutation_kind(tool_input),
            irreversible_actions=("delete_workspace",),
        )
