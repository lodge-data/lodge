"""Network-mapping control tool for the research agent.

Exposes two "last-mile binding" actions under a single Tool so the
registry keeps its one-tool-per-workspace pattern, mirroring
the other build-mode control tools:

- ``upsert_mapping`` — create or patch a :class:`NetworkMapping` row.
- ``set_filters`` — replace the mapping's ``filters`` JSONB catalog.

This tool only binds already-shaped DataTables to the generic network
workspace. Arbitrary reshaping belongs in a workspace-backed data asset
such as a transform or spreadsheet materialization.

Access model: the tool is scoped to ``project_id`` at construction
time (the registry resolves the project from the conversation). Every
write path re-checks that the mapping belongs to the same project —
a prompt-injection that slipped a ``mapping_id`` from another project
hits the service layer's access check and gets ``mapping_not_found``.

The registry's mode gating (see
:class:`backend.core.agent.registry.ToolRegistry`) filters every
control-tier tool out of the manifest in research mode, so this tool
is only visible in build mode by construction — no extra check needed
inside ``execute()``.
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

from backend.core.agent import permissions
from backend.core.agent.contracts import Tool
from backend.core.agent.permissions import ToolPreview
from backend.core.agent.tool_previews import control_preview
from backend.core.network.mappings.service import (
    NetworkMappingNotFoundError,
    NetworkMappingServiceError,
)
from backend.core.network.mappings.service import (
    create_mapping as service_create_mapping,
)
from backend.core.network.mappings.service import (
    load_mapping_with_access as service_load_mapping_with_access,
)
from backend.core.network.mappings.service import (
    update_mapping as service_update_mapping,
)
from backend.models.workspaces.network_mappings import (
    NetworkMapping,
    NetworkMappingCreate,
    NetworkMappingUpdate,
)

_UPSERT_FIELDS: tuple[str, ...] = (
    "display_name",
    "node_table_id",
    "edge_table_id",
    "node_id_col",
    "node_label_col",
    "edge_source_col",
    "edge_target_col",
    "edge_weight_col",
    "color_by_col",
    "size_by_col",
    "shape_by_col",
)


def _uuid_or_none(value: Any, label: str) -> uuid.UUID | None:
    if value is None:
        return None
    if isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(str(value))
    except (ValueError, TypeError) as err:
        raise ValueError(f"{label} must be a UUID string") from err


def _format_table_catalog(tables_meta: tuple[dict[str, Any], ...]) -> str:
    if not tables_meta:
        return "no active DataTables are currently available."
    entries: list[str] = []
    for table in tables_meta[:20]:
        table_id = table.get("id")
        name = table.get("display_name") or table.get("pg_table_name") or "Untitled DataTable"
        columns = table.get("columns") or []
        if isinstance(columns, list):
            column_names = [
                str(column.get("name") if isinstance(column, dict) else column)
                for column in columns[:8]
            ]
        else:
            column_names = []
        column_suffix = f" columns={column_names}" if column_names else ""
        entries.append(f"{name} id={table_id}{column_suffix}")
    if len(tables_meta) > 20:
        entries.append(f"... {len(tables_meta) - 20} more omitted")
    return "; ".join(entries)


class NetworkMappingControlTool(Tool):
    """Action-dispatched control tool for the network workspace.

    Actions:

    - ``upsert_mapping``: if ``mapping_id`` is provided, patches that
      mapping; otherwise creates a new one. For create, required fields
      are ``display_name``, ``node_table_id``, ``node_id_col``,
      ``edge_source_col``, ``edge_target_col``.
    - ``set_filters``: replaces the ``filters`` catalog on an existing
      mapping.
    """

    def __init__(
        self,
        session_factory,
        project_id: uuid.UUID,
        tables_meta: tuple[dict[str, Any], ...] = (),
    ) -> None:
        self._session_factory = session_factory
        self._project_id = project_id
        self._tables_meta = tables_meta

    def name(self) -> str:
        return "network_mapping_control"

    def schema(self) -> dict:
        table_catalog = _format_table_catalog(self._tables_meta)
        return {
            "name": self.name(),
            "description": (
                "Configure a network mapping that binds uploaded data "
                "tables to the generic network workspace. Use this after "
                "any data reshaping has been materialized through a "
                "workspace-backed data asset. Two actions: "
                "'upsert_mapping' creates a new mapping or patches an "
                "existing one (pass mapping_id to patch), and "
                "'set_filters' replaces the filter catalog on an "
                "existing mapping. On success returns a "
                "workspace_command that opens the network workspace "
                "with the mapping loaded.\n\n"
                "DataTable UUIDs to pass as ``node_table_id`` / "
                "``edge_table_id`` come from the available DataTable "
                f"catalog for this project: {table_catalog}"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["upsert_mapping", "set_filters"],
                        "description": (
                            "upsert_mapping: create (no mapping_id) or "
                            "patch (with mapping_id) a NetworkMapping. "
                            "set_filters: replace the filter catalog "
                            "on an existing mapping."
                        ),
                    },
                    "mapping_id": {
                        "type": "string",
                        "description": (
                            "Existing mapping UUID. Required for "
                            "set_filters; optional for upsert_mapping "
                            "(presence = update)."
                        ),
                    },
                    "display_name": {
                        "type": "string",
                        "description": "Human-readable mapping name.",
                    },
                    "node_table_id": {
                        "type": "string",
                        "description": "DataTable UUID backing the nodes.",
                    },
                    "edge_table_id": {
                        "type": "string",
                        "description": (
                            "DataTable UUID backing the edges. Omit if "
                            "the node table is itself an edge list."
                        ),
                    },
                    "node_id_col": {
                        "type": "string",
                        "description": "Column on node_table holding node IDs.",
                    },
                    "node_label_col": {
                        "type": "string",
                        "description": "Column for human-readable node labels.",
                    },
                    "edge_source_col": {
                        "type": "string",
                        "description": "Column on edge_table for the source node ID.",
                    },
                    "edge_target_col": {
                        "type": "string",
                        "description": "Column on edge_table for the target node ID.",
                    },
                    "edge_weight_col": {
                        "type": "string",
                        "description": "Optional column for edge weights.",
                    },
                    "color_by_col": {
                        "type": "string",
                        "description": "Node attribute driving color bucketing.",
                    },
                    "size_by_col": {
                        "type": "string",
                        "description": "Node attribute driving size scaling.",
                    },
                    "shape_by_col": {
                        "type": "string",
                        "description": "Node attribute driving shape bucketing.",
                    },
                    "filters": {
                        "type": "array",
                        "description": (
                            "Filter catalog for the workspace UI. Each "
                            "entry: {col, type: "
                            "'multi'|'range'|'daterange', display_name}."
                        ),
                        "items": {
                            "type": "object",
                            "properties": {
                                "col": {"type": "string"},
                                "type": {
                                    "type": "string",
                                    "enum": ["multi", "range", "daterange"],
                                },
                                "display_name": {"type": "string"},
                            },
                            "required": ["col", "type", "display_name"],
                        },
                    },
                },
                "required": ["action"],
            },
        }

    def _load_for_write(self, session, mapping_id: uuid.UUID) -> NetworkMapping:
        return service_load_mapping_with_access(
            session, mapping_id, expected_project_id=self._project_id
        )

    def _upsert_sync(self, tool_input: dict) -> Any:
        mapping_id = _uuid_or_none(tool_input.get("mapping_id"), "mapping_id")

        with self._session_factory() as session:
            if mapping_id is None:
                # Create path — spell out required fields so we can
                # return friendly error messages instead of generic
                # pydantic validation failures.
                required = (
                    "display_name",
                    "node_table_id",
                    "node_id_col",
                    "edge_source_col",
                    "edge_target_col",
                )
                missing = [f for f in required if not tool_input.get(f)]
                if missing:
                    return {"error": ("upsert_mapping (create) requires: " + ", ".join(missing))}
                try:
                    node_table_id = _uuid_or_none(tool_input.get("node_table_id"), "node_table_id")
                    if node_table_id is None:
                        raise ValueError("node_table_id must be a UUID string")
                    payload = NetworkMappingCreate(
                        project_id=self._project_id,
                        display_name=tool_input["display_name"],
                        node_table_id=node_table_id,
                        edge_table_id=_uuid_or_none(
                            tool_input.get("edge_table_id"), "edge_table_id"
                        ),
                        node_id_col=tool_input["node_id_col"],
                        node_label_col=tool_input.get("node_label_col"),
                        edge_source_col=tool_input["edge_source_col"],
                        edge_target_col=tool_input["edge_target_col"],
                        edge_weight_col=tool_input.get("edge_weight_col"),
                        color_by_col=tool_input.get("color_by_col"),
                        size_by_col=tool_input.get("size_by_col"),
                        shape_by_col=tool_input.get("shape_by_col"),
                        filters=tool_input.get("filters") or [],
                    )
                except ValueError as err:
                    return {"error": str(err)}

                try:
                    mapping = service_create_mapping(session, payload)
                except NetworkMappingServiceError as err:
                    return {"error": str(err)}

            else:
                # Update path — only fields the agent explicitly set
                # are patched. Missing keys leave stored values alone.
                try:
                    mapping = self._load_for_write(session, mapping_id)
                except NetworkMappingNotFoundError:
                    return {"error": "mapping_not_found"}

                update_fields: dict[str, Any] = {}
                for key in _UPSERT_FIELDS:
                    if key not in tool_input:
                        continue
                    value = tool_input[key]
                    if key in ("node_table_id", "edge_table_id"):
                        value = _uuid_or_none(value, key)
                    update_fields[key] = value
                if "filters" in tool_input:
                    update_fields["filters"] = tool_input.get("filters") or []

                if not update_fields:
                    return {"error": ("upsert_mapping (update) needs at least one field to patch")}

                try:
                    update_payload = NetworkMappingUpdate(**update_fields)
                except ValueError as err:
                    return {"error": str(err)}
                try:
                    mapping = service_update_mapping(session, mapping, update_payload)
                except NetworkMappingServiceError as err:
                    return {"error": str(err)}

            return {
                "mapping_id": str(mapping.id),
                "display_name": mapping.display_name,
                "render_hint": "workspace_command",
                "command": {
                    "open_workspace": "network",
                    "source": "mapping",
                    "mapping_id": str(mapping.id),
                },
            }

    def _set_filters_sync(self, tool_input: dict) -> Any:
        mapping_id = _uuid_or_none(tool_input.get("mapping_id"), "mapping_id")
        if mapping_id is None:
            return {"error": "set_filters requires mapping_id"}

        raw_filters = tool_input.get("filters")
        if raw_filters is None:
            return {"error": "set_filters requires filters"}
        if not isinstance(raw_filters, list):
            return {"error": "filters must be a list"}

        with self._session_factory() as session:
            try:
                mapping = self._load_for_write(session, mapping_id)
            except NetworkMappingNotFoundError:
                return {"error": "mapping_not_found"}

            try:
                update_payload = NetworkMappingUpdate(filters=raw_filters)
            except ValueError as err:
                return {"error": str(err)}

            try:
                mapping = service_update_mapping(session, mapping, update_payload)
            except NetworkMappingServiceError as err:
                return {"error": str(err)}

            return {
                "mapping_id": str(mapping.id),
                "filters": list(mapping.filters or []),
                "render_hint": "workspace_command",
                "command": {
                    "mapping_id": str(mapping.id),
                    "filters_updated": True,
                },
            }

    def _execute_sync(self, tool_input: dict) -> Any:
        action = tool_input.get("action")
        if action == "upsert_mapping":
            return self._upsert_sync(tool_input)
        if action == "set_filters":
            return self._set_filters_sync(tool_input)
        return {"error": f"Unsupported action: {action!r}"}

    async def execute(self, tool_input: dict) -> Any:
        try:
            return await asyncio.to_thread(self._execute_sync, tool_input)
        except ValueError as err:
            return {"error": str(err)}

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
            workspace_kind="network_mapping",
            mutation_kind=self.mutation_kind(tool_input),
            irreversible_actions=("delete",),
        )
