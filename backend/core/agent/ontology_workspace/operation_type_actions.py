"""Operation-type (action-type) authoring for the Ontology Studio.

Foundry keeps object types, link types, and action types in one place;
these moved here when the Operations workspace was retired. The object
and relationship-type actions that came with them were deleted rather
than moved: ``create_entity_type`` with ``stratum='operational'`` and
``create_relationship_type`` on this same tool already did the identical
write, and an agent choosing between two spellings of one action was
guessing.
"""

from __future__ import annotations

from typing import Any

from backend.core.agent.provenance import provenance_marker
from backend.models.knowledge.ontology_operations import OntologyOperationTypeDefinition
from backend.modules.ontology.operations import create_operation_type, update_operation_type
from backend.modules.ontology.overlap import overlapping_operation_types

from .shared import (
    _dict_field,
    _list_field,
    _operation_type_payload,
    _optional_text,
    _require_text,
    _resolve_type_by_id_or_name,
)


class OntologyOperationTypeActionsMixin:
    def _create_operation_type(self: Any, tool_input: dict[str, Any]) -> dict[str, Any]:
        with self._session_factory() as session:
            self._require_write_access(session, required_capability="ontology.workspace.administer")
            workspace = self._anchor_workspace(session, tool_input)
            project = self._project(session)
            name = _require_text(tool_input, "name", max_length=64)
            target_entity_type = _require_text(tool_input, "target_entity_type", max_length=64)
            effect_schema = _dict_field(tool_input, "effect_schema", {})
            overlaps = overlapping_operation_types(
                session,
                project_id=project.id,
                target_entity_type=target_entity_type,
                effect_schema=effect_schema,
                exclude_name=name,
                scope="active",
            )
            if overlaps and not bool(tool_input.get("allow_overlap")):
                names = ", ".join(item["name"] for item in overlaps[:5])
                return {
                    "error": (
                        f"Operation type '{name}' on '{target_entity_type}' writes the same "
                        f"graph footprint as {len(overlaps)} existing operation type(s): {names}. "
                        "Reuse or extend an existing operation type instead of creating a "
                        "parallel one, or retry with allow_overlap=true if a separate workflow "
                        "is genuinely required."
                    ),
                    "code": "overlapping_operation_type",
                    "existing_operation_types": overlaps,
                }
            row = create_operation_type(
                session,
                project=project,
                name=name,
                display_name=_require_text(tool_input, "display_name", max_length=128),
                description=_optional_text(tool_input, "description", max_length=4096),
                target_entity_type=target_entity_type,
                parameter_schema=_dict_field(tool_input, "parameter_schema", {}),
                allowed_source_states=_list_field(tool_input, "allowed_source_states", []),
                resulting_state=_optional_text(tool_input, "resulting_state", max_length=64),
                approval_policy=_dict_field(tool_input, "approval_policy", {}),
                side_effect_kind=str(tool_input.get("side_effect_kind") or "none"),
                execution_adapter=str(tool_input.get("execution_adapter") or "noop"),
                adapter_config=_dict_field(tool_input, "adapter_config", {}),
                effect_schema=effect_schema,
                actor_id=self._user_id,
            )
            records = self._record_definition_generation(
                session,
                workspace,
                action="create_operation_type",
                definition_kind="operation_type",
                definition_id=row.id,
                name=row.name,
            )
            session.commit()
            session.refresh(row)
            payload: dict[str, Any] = {
                "action": "create_operation_type",
                "operation_type": _operation_type_payload(row),
            }
            if overlaps:
                payload["existing_similar_operation_types"] = overlaps
            return provenance_marker(payload, records=records)

    def _update_operation_type(self: Any, tool_input: dict[str, Any]) -> dict[str, Any]:
        with self._session_factory() as session:
            self._require_write_access(session, required_capability="ontology.workspace.administer")
            workspace = self._anchor_workspace(session, tool_input)
            row = _resolve_type_by_id_or_name(
                session,
                OntologyOperationTypeDefinition,
                project_id=self._project_id,
                type_id=tool_input.get("operation_type_id"),
                name=tool_input.get("name"),
                label="operation_type",
            )
            project = self._project(session)
            updated = update_operation_type(
                session,
                operation_type=row,
                project=project,
                display_name=(
                    _optional_text(tool_input, "display_name", max_length=128)
                    if "display_name" in tool_input
                    else row.display_name
                ),
                description=(
                    _optional_text(tool_input, "description", max_length=4096)
                    if "description" in tool_input
                    else row.description
                ),
                target_entity_type=(
                    _optional_text(tool_input, "target_entity_type", max_length=64)
                    if "target_entity_type" in tool_input
                    else row.target_entity_type
                ),
                parameter_schema=(
                    _dict_field(tool_input, "parameter_schema", row.parameter_schema or {})
                    if "parameter_schema" in tool_input
                    else row.parameter_schema
                ),
                allowed_source_states=(
                    _list_field(
                        tool_input,
                        "allowed_source_states",
                        row.allowed_source_states or [],
                    )
                    if "allowed_source_states" in tool_input
                    else row.allowed_source_states
                ),
                resulting_state=(
                    _optional_text(tool_input, "resulting_state", max_length=64)
                    if "resulting_state" in tool_input
                    else row.resulting_state
                ),
                approval_policy=(
                    _dict_field(tool_input, "approval_policy", row.approval_policy or {})
                    if "approval_policy" in tool_input
                    else row.approval_policy
                ),
                side_effect_kind=(
                    str(tool_input.get("side_effect_kind") or row.side_effect_kind)
                    if "side_effect_kind" in tool_input
                    else row.side_effect_kind
                ),
                execution_adapter=(
                    str(tool_input.get("execution_adapter") or row.execution_adapter)
                    if "execution_adapter" in tool_input
                    else row.execution_adapter
                ),
                adapter_config=(
                    _dict_field(tool_input, "adapter_config", row.adapter_config or {})
                    if "adapter_config" in tool_input
                    else row.adapter_config
                ),
                effect_schema=(
                    _dict_field(tool_input, "effect_schema", row.effect_schema or {})
                    if "effect_schema" in tool_input
                    else row.effect_schema
                ),
                actor_id=self._user_id,
            )
            records = self._record_definition_generation(
                session,
                workspace,
                action="update_operation_type",
                definition_kind="operation_type",
                definition_id=updated.id,
                name=updated.name,
            )
            session.commit()
            session.refresh(updated)
            return provenance_marker(
                {
                    "action": "update_operation_type",
                    "operation_type": _operation_type_payload(updated),
                },
                records=records,
            )
