"""Unit tests for :class:`ControlNetworkWorkspaceTool`.

The tool is a thin passthrough of a whitelisted field set — the
chat workspace dispatcher on the frontend does all the interesting
work. These tests assert the schema + passthrough contract so
frontend changes and backend tool changes don't drift silently.
"""

from __future__ import annotations

import pytest

from backend.core.agent.network_workspace.control_tool import ControlNetworkWorkspaceTool


@pytest.fixture
def tool() -> ControlNetworkWorkspaceTool:
    return ControlNetworkWorkspaceTool()


class TestSchema:
    def test_tool_name_is_network_specific(self, tool: ControlNetworkWorkspaceTool) -> None:
        assert tool.name() == "control_network_workspace"
        assert tool.schema()["name"] == "control_network_workspace"

    def test_pane_scoped_fields_are_documented(self, tool: ControlNetworkWorkspaceTool) -> None:
        """Every pane-scoped field the frontend dispatcher reads must
        appear in the tool schema — otherwise the agent has no way to
        invoke it."""
        props = tool.schema()["parameters"]["properties"]
        expected = {
            "pane_index",
            "action",
            "source_spec",
            "entity_types",
            "relationship_types",
            "min_mention_count",
            "max_nodes",
            "center_entity_id",
            "hops",
            "mapping_filters",
            "node_size",
            "color_mode",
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
            "view_mode",
            "geo_camera",
            "geo_temporal",
            "geo_timeline_collapsed",
            "geo_map_mode",
            "geo_region_entity_type",
            "geo_show_labels",
            "geo_show_imagery",
            "geo_overlays",
            "geo_space_time_search",
            "drawn_zones",
            "geo_annotations",
        }
        assert expected.issubset(props.keys()), expected - props.keys()
        assert "focus_entity_id" not in props

    def test_lifecycle_actions_enumerated(self, tool: ControlNetworkWorkspaceTool) -> None:
        actions = tool.schema()["parameters"]["properties"]["action"]["enum"]
        assert set(actions) == {
            "add_pane",
            "close_pane",
            "set_source",
            "set_active_pane",
        }

    def test_source_spec_schema_matches_dataset_switcher_selection(
        self, tool: ControlNetworkWorkspaceTool
    ) -> None:
        spec = tool.schema()["parameters"]["properties"]["source_spec"]
        kinds = spec["properties"]["kind"]["enum"]
        # Must match ``NetworkSourceSelection.kind`` on the frontend —
        # DatasetSwitcher.tsx is the canonical type.
        assert set(kinds) == {"ontology", "mapping", "publication"}

    def test_center_entity_id_guides_topology_verified_neighborhoods(
        self, tool: ControlNetworkWorkspaceTool
    ) -> None:
        description = tool.schema()["parameters"]["properties"]["center_entity_id"]["description"]

        assert "query_project_sql graph_nodes" in description
        assert "degree > 0" in description
        assert "semantic search hit" in description

    def test_highlight_nodes_is_distinct_from_path_highlighting(
        self, tool: ControlNetworkWorkspaceTool
    ) -> None:
        description = tool.schema()["parameters"]["properties"]["highlight_nodes"]["description"]

        assert "arbitrary set" in description
        assert "without implying they form one ordered path" in description
        assert "user asks which nodes to know about" in description

    def test_include_subgraph_documents_visual_merge(
        self, tool: ControlNetworkWorkspaceTool
    ) -> None:
        description = tool.schema()["parameters"]["properties"]["include_subgraph"]["description"]

        assert "Merge a small, already-computed subgraph" in description
        assert "after traverse_ontology or query_project_sql" in description
        assert "outside the current graph window" in description
        assert "source, target, and relationship_type" in description


class TestExecute:
    @pytest.mark.asyncio
    async def test_passes_through_known_keys_only(self, tool: ControlNetworkWorkspaceTool) -> None:
        result = await tool.execute(
            {
                "pane_index": 2,
                "entity_types": ["person"],
                "shape_mode": "entity_type",
                "color_mode": "community",
                "unknown_field": "dropped",
            }
        )
        assert result["render_hint"] == "workspace_command"
        cmd = result["command"]
        assert cmd == {
            "pane_index": 2,
            "entity_types": ["person"],
            "shape_mode": "entity_type",
            "color_mode": "community",
        }
        assert "unknown_field" not in cmd

    @pytest.mark.asyncio
    async def test_center_entity_id_null_string_normalised(
        self, tool: ControlNetworkWorkspaceTool
    ) -> None:
        """The schema documents ``center_entity_id='null'`` as the
        clear signal — the tool must decode it to Python ``None`` so
        the frontend receives an explicit clear rather than a string
        value."""
        result = await tool.execute({"center_entity_id": "null"})
        assert result["command"]["center_entity_id"] is None

    @pytest.mark.asyncio
    async def test_include_subgraph_passes_through(self, tool: ControlNetworkWorkspaceTool) -> None:
        subgraph = {
            "nodes": [
                {
                    "id": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
                    "label": "Non-alcoholic Steatohepatitis",
                    "entity_type": "disease",
                },
                {
                    "id": "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
                    "label": "Semaglutide NASH trial",
                    "entity_type": "clinical_trial",
                },
            ],
            "edges": [
                {
                    "source": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
                    "target": "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
                    "relationship_type": "studied_in_clinical_trial",
                }
            ],
            "highlight_entity_ids": [
                "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
                "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
            ],
        }

        result = await tool.execute({"include_subgraph": subgraph})

        assert result["command"]["include_subgraph"] == subgraph

    @pytest.mark.asyncio
    async def test_empty_input_returns_error(self, tool: ControlNetworkWorkspaceTool) -> None:
        result = await tool.execute({})
        assert "error" in result

    @pytest.mark.asyncio
    async def test_action_with_source_spec_roundtrip(
        self, tool: ControlNetworkWorkspaceTool
    ) -> None:
        payload = {
            "action": "add_pane",
            "source_spec": {
                "kind": "mapping",
                "id": "00000000-0000-4000-8000-000000000001",
                "name": "Funder network",
            },
        }
        result = await tool.execute(payload)
        assert result["command"]["action"] == "add_pane"
        assert result["command"]["source_spec"] == payload["source_spec"]

    @pytest.mark.asyncio
    async def test_reset_and_reset_all_are_distinct_passthroughs(
        self, tool: ControlNetworkWorkspaceTool
    ) -> None:
        a = await tool.execute({"reset": True})
        b = await tool.execute({"reset_all": True})
        assert a["command"] == {"reset": True}
        assert b["command"] == {"reset_all": True}

    @pytest.mark.asyncio
    async def test_geographic_investigation_state_passes_through(
        self, tool: ControlNetworkWorkspaceTool
    ) -> None:
        camera = {
            "longitude": -87.6298,
            "latitude": 41.8814,
            "zoom": 12.2,
            "pitch": 35,
            "bearing": 0,
        }
        annotation = {
            "id": "decision-1",
            "kind": "point",
            "label": "Dispatch decision",
            "geometry": {"type": "Point", "coordinates": [-87.62, 41.88]},
            "created_at": "2026-08-12T12:00:00Z",
        }

        result = await tool.execute(
            {
                "pane_index": 0,
                "geo_camera": camera,
                "geo_timeline_collapsed": False,
                "geo_map_mode": "points",
                "geo_show_labels": True,
                "geo_show_imagery": True,
                "drawn_zones": [],
                "geo_annotations": [annotation],
            }
        )

        assert result["command"]["geo_camera"] == camera
        assert result["command"]["geo_annotations"] == [annotation]
        assert result["command"]["geo_show_imagery"] is True

    @pytest.mark.asyncio
    async def test_manages_the_workspace_situation(self, tool: ControlNetworkWorkspaceTool) -> None:
        situation = {
            "title": "Delayed fleet response",
            "question": "Which assets can recover the route?",
            "summary": "Two vehicles are outside the service window.",
            "next_action": "Compare recovery operations",
            "status": "active",
            "severity": "elevated",
        }

        result = await tool.execute({"situation": situation, "open_investigation": True})

        assert result["command"] == {
            "situation": situation,
            "open_investigation": True,
        }

    @pytest.mark.asyncio
    async def test_refuses_invalid_situation_without_emitting_a_clear_command(
        self, tool: ControlNetworkWorkspaceTool
    ) -> None:
        result = await tool.execute({"situation": {"status": "active"}})

        assert result == {"error": "situation.title is required"}
        assert "command" not in result


class TestViewMode:
    """``view_mode`` is the only field whose meaning depends on the
    lifecycle action in the same call, so the resolution happens here
    rather than being re-derived by each frontend host."""

    @pytest.mark.asyncio
    async def test_view_mode_targets_an_existing_pane(
        self, tool: ControlNetworkWorkspaceTool
    ) -> None:
        result = await tool.execute({"pane_index": 2, "view_mode": "geographic"})
        assert result["command"] == {"pane_index": 2, "view_mode": "geographic"}

    @pytest.mark.asyncio
    async def test_spatial_view_targets_an_existing_pane(
        self, tool: ControlNetworkWorkspaceTool
    ) -> None:
        result = await tool.execute({"pane_index": 1, "view_mode": "spatial"})
        assert result["command"] == {"pane_index": 1, "view_mode": "spatial"}

    @pytest.mark.asyncio
    async def test_add_pane_folds_view_mode_into_the_source_spec(
        self, tool: ControlNetworkWorkspaceTool
    ) -> None:
        """The pane does not exist yet, so the mode has to travel with
        the spec the pane is built from."""
        result = await tool.execute({"action": "add_pane", "view_mode": "geographic"})
        assert result["command"] == {
            "action": "add_pane",
            "source_spec": {"kind": "ontology", "view": "geographic"},
        }

    @pytest.mark.asyncio
    async def test_set_source_folds_view_mode_into_the_source_spec(
        self, tool: ControlNetworkWorkspaceTool
    ) -> None:
        result = await tool.execute(
            {
                "action": "set_source",
                "pane_index": 1,
                "source_spec": {"kind": "ontology"},
                "view_mode": "geographic",
            }
        )
        assert result["command"]["source_spec"] == {
            "kind": "ontology",
            "view": "geographic",
        }
        assert "view_mode" not in result["command"]

    @pytest.mark.asyncio
    async def test_geographic_on_a_mapping_pane_is_refused(
        self, tool: ControlNetworkWorkspaceTool
    ) -> None:
        result = await tool.execute(
            {
                "action": "add_pane",
                "source_spec": {
                    "kind": "mapping",
                    "id": "00000000-0000-4000-8000-000000000001",
                    "name": "Funders",
                },
                "view_mode": "geographic",
            }
        )
        assert "error" in result
        assert "ontology" in result["error"]

    @pytest.mark.asyncio
    async def test_spatial_on_a_mapping_pane_is_refused(
        self, tool: ControlNetworkWorkspaceTool
    ) -> None:
        result = await tool.execute(
            {
                "action": "add_pane",
                "source_spec": {
                    "kind": "mapping",
                    "id": "00000000-0000-4000-8000-000000000001",
                    "name": "Funders",
                },
                "view_mode": "spatial",
            }
        )
        assert "error" in result
        assert "ontology" in result["error"]

    @pytest.mark.asyncio
    async def test_view_mode_with_reset_all_is_refused(
        self, tool: ControlNetworkWorkspaceTool
    ) -> None:
        result = await tool.execute({"reset_all": True, "view_mode": "geographic"})
        assert "error" in result
        assert "reset_all" in result["error"]

    @pytest.mark.asyncio
    async def test_relational_add_pane_still_carries_the_mode(
        self, tool: ControlNetworkWorkspaceTool
    ) -> None:
        result = await tool.execute({"action": "add_pane", "view_mode": "relational"})
        assert result["command"]["source_spec"]["view"] == "relational"


class TestPassthroughAlignment:
    def test_every_schema_property_is_passthrough(self, tool: ControlNetworkWorkspaceTool) -> None:
        """Guard against schema-vs-PASSTHROUGH_KEYS drift: adding a
        schema field without wiring it into the passthrough list
        silently drops the agent's input."""
        schema_props = set(tool.schema()["parameters"]["properties"].keys())
        passthrough = set(tool._PASSTHROUGH_KEYS)
        assert schema_props == passthrough, schema_props.symmetric_difference(passthrough)
