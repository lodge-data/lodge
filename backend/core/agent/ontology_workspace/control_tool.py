from __future__ import annotations

import asyncio
import uuid
from typing import Any

from fastapi import HTTPException

from backend.core.agent.contracts import Tool
from backend.core.agent.permissions import ToolPreview
from backend.core.agent.project_capabilities import require_project_capabilities
from backend.core.agent.tool_previews import control_preview
from backend.core.agent.workspace_provenance import (
    record_workspace_action,
    record_workspace_definition_generation,
)
from backend.core.auth.base import AuthUser
from backend.core.authz.capabilities import capability_mutates
from backend.core.policies.compliance_gates import (
    ProjectPolicyOperation,
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.models.projects.projects import Project
from backend.models.workspaces.ontology import OntologyWorkspace
from backend.modules.assets import AssetKind

from . import (
    embedding_reconcile_actions,
    geofence_actions,
    platform_model_actions,
    resolution_contract_actions,
    rule_actions,
)
from .action_receipts import attach_action_receipt
from .control_definition_actions import OntologyDefinitionActionsMixin
from .control_run_actions import OntologyRunActionsMixin
from .control_schema import (
    CONTROL_ONTOLOGY_WORKSPACE_SCHEMA,
    DEFINITION_ACTIONS,
    EMBEDDING_RECONCILE_ACTIONS,
    EMBEDDING_RECONCILE_MUTATION_ACTIONS,
    GEO_ACTIONS,
    GEOFENCE_MUTATION_ACTIONS,
    OPERATION_TYPE_ACTIONS,
    PLATFORM_MODEL_ACTIONS,
    RESOLUTION_CONTRACT_ACTIONS,
    RULE_MUTATION_ACTIONS,
    RUN_ACTIONS,
    STATE_ACTIONS,
    TABULAR_ACTIONS,
    WORKSPACE_ACTIONS,
)
from .control_tabular_mixin import OntologyTabularControlMixin
from .control_workspace_actions import OntologyWorkspaceActionsMixin
from .operation_type_actions import OntologyOperationTypeActionsMixin
from .shared import (
    _ontology_definition_locator,
    _resolve_workspace,
    _uuid,
)


class OntologyWorkspaceControlTool(
    OntologyWorkspaceActionsMixin,
    OntologyDefinitionActionsMixin,
    OntologyOperationTypeActionsMixin,
    OntologyRunActionsMixin,
    OntologyTabularControlMixin,
    Tool,
):
    """Mutating control plane for the Ontology Studio.

    Object types, relationship types, action types, and the rules that fire
    them are authored here together, the way Foundry keeps them in Ontology
    Manager. The Operations workspace used to own the last two and reached
    the same tables through a second tool; that tool has been retired into
    this one.

    Definition writes go through the existing ontology validators
    (``entity_types`` / ``relationship_types`` services); run control
    mirrors the admin route semantics exactly.
    Project-resolution state resets are deliberately not exposed here.
    """

    def __init__(
        self,
        session_factory,
        project_id: uuid.UUID,
        conversation_id: uuid.UUID | None = None,
        auth_user: AuthUser | None = None,
        user_id: uuid.UUID | None = None,
        fallback_workspace_id: str | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._project_id = project_id
        self._conversation_id = conversation_id
        self._auth_user = auth_user
        self._user_id = user_id
        self._fallback_workspace_id = fallback_workspace_id

    def name(self) -> str:
        return "control_ontology_workspace"

    def delegation_capabilities(self) -> frozenset[str]:
        return frozenset({"ontology.schema.write", "model.write"})

    def history_token_budget(self) -> int | None:
        # Column profiles are the evidence for the mapping decision the agent
        # is about to make; shortening them drops columns out of the middle of
        # a schema rather than the tail of a list, and the agent then maps
        # against a table it cannot fully see.
        return 6_000

    def mutation_kind(self, tool_input: dict[str, Any]) -> str:
        action = str(tool_input.get("action") or "").strip()
        if action in WORKSPACE_ACTIONS:
            return "asset_state"
        if action in DEFINITION_ACTIONS:
            return "ontology_definition"
        if action in RUN_ACTIONS:
            return "ontology_run_control"
        if action in TABULAR_ACTIONS:
            return "read" if action == "list_table_mappings" else "ontology_run_control"
        if action in STATE_ACTIONS | GEO_ACTIONS:
            return "ontology_run_control"
        if action in RESOLUTION_CONTRACT_ACTIONS:
            return "read" if action == "list_resolution_contracts" else "ontology_run_control"
        if action in PLATFORM_MODEL_ACTIONS:
            return "read" if action == "list_platform_models" else "asset_state"
        if action in EMBEDDING_RECONCILE_ACTIONS:
            # Queueing or stopping a reconcile spends real embedding compute and
            # changes what the next resolution run can see, so it is run control.
            # list_embedding_reconcile_runs is the poll that follows it and must
            # stay a read, or the loop would prompt for a status check.
            return (
                "ontology_run_control" if action in EMBEDDING_RECONCILE_MUTATION_ACTIONS else "read"
            )
        if action in OPERATION_TYPE_ACTIONS:
            return "ontology_definition"
        if action in GEOFENCE_MUTATION_ACTIONS:
            # A fence is a durable object that rules act on, so authoring or
            # retiring one is a definition change the loop must take provenance
            # for and the operator must see. list_geofences is deliberately
            # absent: it is the read a rule author does to find a geofence_id.
            return "ontology_definition"
        if action in RULE_MUTATION_ACTIONS:
            # Authoring or arming a rule is a real change to what the project
            # will do on its own. The loop demands provenance for it, and an
            # operator should see it in the approval prompt. list_rules and
            # simulate_rule are deliberately absent: they are pure reads.
            return "ontology_definition"
        return "read"

    def schema(self) -> dict:
        return {"name": self.name(), **CONTROL_ONTOLOGY_WORKSPACE_SCHEMA}

    async def execute(self, tool_input: dict) -> Any:
        try:
            return await asyncio.to_thread(self._execute_sync, tool_input)
        except Exception as err:
            return {"error": str(err)}

    def _execute_sync(self, tool_input: dict[str, Any]) -> Any:
        action = str(tool_input.get("action") or "").strip()
        handlers = {
            "create_workspace": self._create_workspace,
            "rename_workspace": self._rename_workspace,
            "update_settings": self._update_settings,
            "create_entity_type": self._create_entity_type,
            "update_entity_type": self._update_entity_type,
            "place_entity_type_geometry": self._place_entity_type_geometry,
            "deprecate_entity_type": self._deprecate_entity_type,
            "undeprecate_entity_type": self._undeprecate_entity_type,
            "create_relationship_type": self._create_relationship_type,
            "update_relationship_type": self._update_relationship_type,
            "deprecate_relationship_type": self._deprecate_relationship_type,
            "undeprecate_relationship_type": self._undeprecate_relationship_type,
            "merge_property_values": self._merge_property_values,
            "start_extraction_batch": self._start_extraction_batch,
            "pause_extraction_batch": self._pause_extraction_batch,
            "resume_extraction_batch": self._resume_extraction_batch,
            "cancel_extraction_batch": self._cancel_extraction_batch,
            "start_resolution_run": self._start_resolution_run,
            "cancel_resolution_run": self._cancel_resolution_run,
            "profile_table": self._profile_table,
            "create_table_mapping": self._create_table_mapping,
            "materialize_table_mapping": self._materialize_table_mapping,
            "cancel_table_materialization": self._cancel_table_materialization,
            "list_table_mappings": self._list_table_mappings,
            "retire_table_mapping": self._retire_table_mapping,
            "pause_table_mapping": self._set_table_mapping_refresh_paused,
            "resume_table_mapping": self._set_table_mapping_refresh_paused,
            "preview_table_mapping_purge": self._start_table_mapping_purge,
            "purge_table_mapping": self._start_table_mapping_purge,
            "cancel_table_mapping_purge": self._cancel_table_mapping_purge,
            "set_object_states": self._set_object_states,
            "list_resolution_contracts": self._list_resolution_contracts,
            "configure_resolution": self._configure_resolution,
            "list_platform_models": self._list_platform_models,
            "bind_platform_model": self._bind_platform_model,
            "reconcile_entity_embeddings": self._reconcile_entity_embeddings,
            "list_embedding_reconcile_runs": self._list_embedding_reconcile_runs,
            "cancel_embedding_reconcile": self._cancel_embedding_reconcile,
            "create_operation_type": self._create_operation_type,
            "update_operation_type": self._update_operation_type,
            "create_rule": self._create_rule,
            "set_rule_enabled": self._set_rule_enabled,
            "list_rules": self._list_rules,
            "simulate_rule": self._simulate_rule,
            "create_geofence": self._create_geofence,
            "list_geofences": self._list_geofences,
            "archive_geofence": self._archive_geofence,
        }
        handler = handlers.get(action)
        if handler is None:
            return {"error": f"unknown action: {action!r}"}
        try:
            result = handler(tool_input)
            if self.mutation_kind(tool_input) != "read":
                result = attach_action_receipt(
                    result,
                    action=action,
                    workspace_id=str(self._workspace_id(tool_input)),
                )
            return result
        except HTTPException as err:
            # execute()'s blanket catch would stringify the whole exception;
            # only the detail is the operator-facing message.
            return {"error": str(err.detail)}

    # Rules are module-level functions rather than a mixin: each one is a
    # self-contained authoring path, and binding them here keeps the dispatch
    # table uniform with every other action.
    def _create_rule(self, tool_input: dict[str, Any]) -> Any:
        return rule_actions.create_rule(self, tool_input)

    def _set_rule_enabled(self, tool_input: dict[str, Any]) -> Any:
        return rule_actions.set_rule_enabled(self, tool_input)

    def _list_rules(self, tool_input: dict[str, Any]) -> Any:
        return rule_actions.list_rules(self, tool_input)

    def _simulate_rule(self, tool_input: dict[str, Any]) -> Any:
        return rule_actions.simulate_rule(self, tool_input)

    # Geofences follow the same module-level-function shape as rules: each is
    # a self-contained authoring path over the shared geofence service, and the
    # HTTP route calls that same service.
    def _create_geofence(self, tool_input: dict[str, Any]) -> Any:
        return geofence_actions.create_geofence_action(self, tool_input)

    def _list_geofences(self, tool_input: dict[str, Any]) -> Any:
        return geofence_actions.list_geofences_action(self, tool_input)

    def _archive_geofence(self, tool_input: dict[str, Any]) -> Any:
        return geofence_actions.archive_geofence_action(self, tool_input)

    def _set_object_states(self, tool_input: dict[str, Any]) -> Any:
        from backend.core.agent.ontology_workspace.object_state_actions import (
            set_object_states,
        )

        return set_object_states(self, tool_input)

    def _list_resolution_contracts(self, tool_input: dict[str, Any]) -> Any:
        return resolution_contract_actions.list_resolution_contracts(self, tool_input)

    def _configure_resolution(self, tool_input: dict[str, Any]) -> Any:
        return resolution_contract_actions.configure_resolution(self, tool_input)

    def _list_platform_models(self, tool_input: dict[str, Any]) -> Any:
        return platform_model_actions.list_platform_models(self, tool_input)

    def _bind_platform_model(self, tool_input: dict[str, Any]) -> Any:
        return platform_model_actions.bind_platform_model(self, tool_input)

    # Embedding reconciles prepare the ANN candidate lane a probabilistic run
    # depends on. Same module-level-function shape as rules and geofences: the
    # HTTP route and these actions call one service.
    def _reconcile_entity_embeddings(self, tool_input: dict[str, Any]) -> Any:
        return embedding_reconcile_actions.reconcile_entity_embeddings(self, tool_input)

    def _list_embedding_reconcile_runs(self, tool_input: dict[str, Any]) -> Any:
        return embedding_reconcile_actions.list_embedding_reconcile_runs(self, tool_input)

    def _cancel_embedding_reconcile(self, tool_input: dict[str, Any]) -> Any:
        return embedding_reconcile_actions.cancel_embedding_reconcile(self, tool_input)

    # ------------------------------------------------------------------
    # Access + provenance plumbing

    def _require_write_access(self, session, *, required_capability: str) -> Project:
        """Gate an action on a project capability and the project's policies.

        A project capability, not the system-admin flag. The Studio inherited a
        ``require_admin`` gate from the tenant-wide admin ontology shells it
        replaced, but it has since absorbed the Operations workspace, whose
        surfaces are worked by ordinary project members and whose control tool
        already enforced exactly this ladder against the same definition
        tables. Keeping the system-admin bar would have locked operators out
        of their own project.

        The requirement used to be a ROLE ("admin" or "viewer", the only two
        values any of the forty-four call sites ever passed). It is a capability
        now, and the two it takes were chosen to preserve exactly that split:
        ``ontology.workspace.administer`` is govern grade, held only by the
        built-in admin, and ``ontology.workspace.read`` is read grade, held by
        every project member. ``test_ontology_studio_capability_grades`` pins that
        -- it is the population proof for this surface, because no route
        population lock covers an agent tool. Model actions additionally require
        their own model capability and retain the corresponding Studio tier.
        """
        mutates = capability_mutates(required_capability)
        required = (required_capability, "agent.tool.write") if mutates else (required_capability,)
        require_project_capabilities(
            session,
            self._project_id,
            self._auth_user,
            *required,
            action="operate the Data Map control surface",
        )
        project = self._project(session)
        # A read still passes through the policy gates, but as a read: asking for
        # write clearance on list_rules would refuse a member the capability just
        # admitted. Keyed on capability_mutates rather than on the capability's
        # GRADE, because grade answers who may hold it and mutation answers what
        # exercising it does -- see the asset.comment.write divergence. The enum is
        # written out per branch rather than selected into a variable so the
        # protected operation is visible at the call site, which the
        # project-policy contract requires.
        if not mutates:
            verify_project_export_controls(
                session,
                self._project_id,
                self._auth_user,
                operation=ProjectPolicyOperation.ASSET_READ_METADATA,
            )
            return project
        verify_project_irb_active(
            session,
            self._project_id,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        verify_project_export_controls(
            session,
            self._project_id,
            self._auth_user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        return project

    def _require_admin_write(self, session) -> Project:
        return self._require_write_access(
            session, required_capability="ontology.workspace.administer"
        )

    def _project(self, session) -> Project:
        project = session.get(Project, self._project_id)
        if project is None:
            raise ValueError("Project not found")
        return project

    def _workspace_id(self, tool_input: dict[str, Any]) -> uuid.UUID:
        # A project has one Data Map, so naming it is optional.
        return _uuid(
            tool_input.get("workspace_id") or self._fallback_workspace_id or self._project_id,
            "workspace_id",
        )

    def _anchor_workspace(self, session, tool_input: dict[str, Any]) -> OntologyWorkspace:
        return _resolve_workspace(
            session,
            self._project_id,
            self._workspace_id(tool_input),
            self._auth_user,
        )

    def _record_workspace_action(
        self,
        session,
        workspace: OntologyWorkspace,
        *,
        action: str,
        target_locator: dict[str, Any] | None = None,
        traceability: str = "exact",
        extra: dict[str, Any] | None = None,
    ) -> int:
        return record_workspace_action(
            session,
            context=self._invocation_context,
            target_kind=AssetKind.ONTOLOGY_STUDIO,
            workspace=workspace,
            action=action,
            user_id=self._user_id,
            target_locator=target_locator,
            traceability=traceability,
            extra=extra,
        )

    def _record_definition_generation(
        self,
        session,
        workspace: OntologyWorkspace,
        *,
        action: str,
        definition_kind: str,
        definition_id: uuid.UUID,
        name: str,
    ) -> int:
        return record_workspace_definition_generation(
            session,
            context=self._invocation_context,
            target_kind=AssetKind.ONTOLOGY_STUDIO,
            workspace=workspace,
            action=action,
            definition_kind=definition_kind,
            target_locator=_ontology_definition_locator(
                definition_kind=definition_kind,
                definition_id=definition_id,
                name=name,
            ),
            user_id=self._user_id,
        )

    # ------------------------------------------------------------------
    # Workspace actions

    def preview(self, tool_input: dict[str, Any]) -> ToolPreview | None:
        return control_preview(
            tool_input,
            workspace_kind="ontology_workspace",
            mutation_kind=self.mutation_kind(tool_input),
            irreversible_actions=("delete_workspace", "purge", "reset"),
        )
