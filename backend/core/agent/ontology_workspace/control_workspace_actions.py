"""Workspace-row actions for the Ontology Studio control tool.

Moved verbatim out of ``control_tool.py`` so the merged tool stays inside the
repository's file-length rule. No behaviour changed in the move.
"""

from __future__ import annotations

import uuid
from typing import Any

from backend.core.agent.contracts import AgentInvocationContext
from backend.core.agent.provenance import provenance_marker
from backend.modules.ontology.operations.workspace_settings import (
    validate_workspace_settings_json,
)

from .shared import (
    _dict_field,
    _workspace_payload,
)


class OntologyWorkspaceActionsMixin:
    _auth_user: Any
    _session_factory: Any
    _user_id: uuid.UUID | None
    _invocation_context: AgentInvocationContext | None
    _require_admin_write: Any
    _anchor_workspace: Any
    _record_workspace_action: Any

    def _create_workspace(self, tool_input: dict[str, Any]) -> dict[str, Any]:
        raise ValueError("The Data Map belongs to the project; open it from the sidebar")

    def _rename_workspace(self, tool_input: dict[str, Any]) -> dict[str, Any]:
        raise ValueError("The Data Map belongs to the project and cannot be renamed")

    def _update_settings(self, tool_input: dict[str, Any]) -> dict[str, Any]:
        settings = _dict_field(tool_input, "settings_json", {})
        validate_workspace_settings_json(settings)
        from backend.modules.ontology.studio import save_private_view

        with self._session_factory() as session:
            self._require_admin_write(session)
            workspace = self._anchor_workspace(session, tool_input)
            workspace = save_private_view(session, workspace.project_id, self._auth_user, settings)
            records = self._record_workspace_action(session, workspace, action="update_settings")
            session.commit()
            return provenance_marker(
                {"action": "update_settings", "workspace": _workspace_payload(workspace)},
                records=records,
            )
