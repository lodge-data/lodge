"""Tabular ontology handlers for the Ontology Studio agent control plane."""

from __future__ import annotations

import uuid
from typing import Any

from backend.core.agent.provenance import provenance_marker

from .shared import _ontology_definition_locator
from .tabular_controls import (
    cancel_table_mapping_purge,
    cancel_table_materialization,
    create_table_mapping,
    dispatch_table_mapping_materialization,
    dispatch_table_mapping_purge,
    list_table_mappings,
    materialize_table_mapping,
    profile_table,
    retire_table_mapping,
    set_table_mapping_refresh_paused,
    start_table_mapping_purge,
)


class OntologyTabularControlMixin:
    """Keep DataTable-to-ontology control out of the central dispatcher."""

    _session_factory: Any
    _user_id: uuid.UUID | None
    _auth_user: Any
    _require_admin_write: Any
    _anchor_workspace: Any
    _record_workspace_action: Any

    def _profile_table(self, tool_input: dict[str, Any]) -> Any:
        with self._session_factory() as session:
            project = self._require_admin_write(session)
            workspace = self._anchor_workspace(session, tool_input)
            payload = profile_table(session, project=project, tool_input=tool_input)
            records = self._record_workspace_action(
                session,
                workspace,
                action="profile_table",
                target_locator=_ontology_definition_locator(
                    definition_kind="tabular_profile",
                    definition_id=uuid.UUID(payload["profile_id"]),
                    name=payload["display_name"],
                ),
            )
            session.commit()
        return provenance_marker({"action": "profile_table", **payload}, records=records)

    def _create_table_mapping(self, tool_input: dict[str, Any]) -> Any:
        with self._session_factory() as session:
            project = self._require_admin_write(session)
            workspace = self._anchor_workspace(session, tool_input)
            payload = create_table_mapping(
                session,
                project=project,
                actor_id=self._user_id,
                reader=self._auth_user or self._user_id,
                tool_input=tool_input,
            )
            records = self._record_workspace_action(
                session,
                workspace,
                action="create_table_mapping",
                target_locator=_ontology_definition_locator(
                    definition_kind="tabular_mapping",
                    definition_id=uuid.UUID(payload["mapping_id"]),
                    name=payload["name"],
                ),
            )
            session.commit()
        return provenance_marker({"action": "create_table_mapping", **payload}, records=records)

    def _materialize_table_mapping(self, tool_input: dict[str, Any]) -> Any:
        with self._session_factory() as session:
            project = self._require_admin_write(session)
            workspace = self._anchor_workspace(session, tool_input)
            payload = materialize_table_mapping(
                session,
                project=project,
                actor_id=self._user_id,
                tool_input=tool_input,
            )
            records = self._record_workspace_action(
                session,
                workspace,
                action="materialize_table_mapping",
                target_locator=_ontology_definition_locator(
                    definition_kind="tabular_materialization",
                    definition_id=uuid.UUID(payload["run_id"]),
                    name=payload["mapping_id"],
                ),
            )
            session.commit()
        dispatch_table_mapping_materialization(payload)
        return provenance_marker(
            {"action": "materialize_table_mapping", **payload}, records=records
        )

    def _cancel_table_materialization(self, tool_input: dict[str, Any]) -> Any:
        with self._session_factory() as session:
            project = self._require_admin_write(session)
            workspace = self._anchor_workspace(session, tool_input)
            payload = cancel_table_materialization(
                session,
                project=project,
                tool_input=tool_input,
            )
            records = self._record_workspace_action(
                session,
                workspace,
                action="cancel_table_materialization",
                target_locator=_ontology_definition_locator(
                    definition_kind="tabular_materialization",
                    definition_id=uuid.UUID(payload["run_id"]),
                    name=payload["mapping_id"],
                ),
            )
            session.commit()
        return provenance_marker(
            {"action": "cancel_table_materialization", **payload},
            records=records,
        )

    def _retire_table_mapping(self, tool_input: dict[str, Any]) -> Any:
        with self._session_factory() as session:
            project = self._require_admin_write(session)
            workspace = self._anchor_workspace(session, tool_input)
            payload = retire_table_mapping(
                session,
                project=project,
                actor_id=self._user_id,
                tool_input=tool_input,
            )
            records = self._record_workspace_action(
                session,
                workspace,
                action="retire_table_mapping",
                target_locator=_ontology_definition_locator(
                    definition_kind="tabular_mapping",
                    definition_id=uuid.UUID(payload["mapping_id"]),
                    name=payload["name"],
                ),
            )
            session.commit()
        return provenance_marker({"action": "retire_table_mapping", **payload}, records=records)

    def _set_table_mapping_refresh_paused(self, tool_input: dict[str, Any]) -> Any:
        action = str(tool_input.get("action"))
        with self._session_factory() as session:
            project = self._require_admin_write(session)
            workspace = self._anchor_workspace(session, tool_input)
            payload = set_table_mapping_refresh_paused(
                session,
                project=project,
                actor_id=self._user_id,
                tool_input=tool_input,
                paused=action == "pause_table_mapping",
            )
            records = self._record_workspace_action(
                session,
                workspace,
                action=action,
                target_locator=_ontology_definition_locator(
                    definition_kind="tabular_mapping",
                    definition_id=uuid.UUID(payload["mapping_id"]),
                    name=payload["name"],
                ),
            )
            session.commit()
        return provenance_marker({"action": action, **payload}, records=records)

    def _list_table_mappings(self, tool_input: dict[str, Any]) -> Any:
        with self._session_factory() as session:
            project = self._require_admin_write(session)
            return list_table_mappings(session, project=project)

    def _start_table_mapping_purge(self, tool_input: dict[str, Any]) -> Any:
        with self._session_factory() as session:
            project = self._require_admin_write(session)
            workspace = self._anchor_workspace(session, tool_input)
            payload = start_table_mapping_purge(
                session,
                project=project,
                actor_id=self._user_id,
                tool_input=tool_input,
            )
            records = self._record_workspace_action(
                session,
                workspace,
                action=str(tool_input["action"]),
                target_locator=_ontology_definition_locator(
                    definition_kind="tabular_materialization",
                    definition_id=uuid.UUID(payload["run_id"]),
                    name=payload["mapping_name"],
                ),
            )
            session.commit()
        dispatch_table_mapping_purge(payload)
        return provenance_marker({"action": str(tool_input["action"]), **payload}, records=records)

    def _cancel_table_mapping_purge(self, tool_input: dict[str, Any]) -> Any:
        with self._session_factory() as session:
            project = self._require_admin_write(session)
            workspace = self._anchor_workspace(session, tool_input)
            payload = cancel_table_mapping_purge(
                session,
                project=project,
                actor_id=self._user_id,
                tool_input=tool_input,
            )
            records = self._record_workspace_action(
                session,
                workspace,
                action="cancel_table_mapping_purge",
                target_locator=_ontology_definition_locator(
                    definition_kind="tabular_materialization",
                    definition_id=uuid.UUID(payload["run_id"]),
                    name=payload["mapping_name"],
                ),
            )
            session.commit()
        return provenance_marker(
            {"action": "cancel_table_mapping_purge", **payload}, records=records
        )
