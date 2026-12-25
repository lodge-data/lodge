from __future__ import annotations

import asyncio
import uuid
from typing import Any

from sqlmodel import col, select

from backend.core.agent.contracts import Tool
from backend.core.agent.loop.model_payload import PageSpec
from backend.core.agent.project_capabilities import require_project_capabilities
from backend.core.auth.base import AuthUser
from backend.core.policies.compliance_gates import (
    ProjectPolicyOperation,
    verify_project_export_controls,
)
from backend.models.knowledge.entity_resolution_decisions import (
    RESOLUTION_DECISION_PROPOSED,
    RESOLUTION_DECISION_STATUSES,
)
from backend.models.knowledge.entity_type_definitions import STRATA
from backend.models.knowledge.ontology_extraction_batches import (
    BATCH_STATUSES,
    OntologyExtractionBatch,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.entity_types import list_type_definitions
from backend.modules.ontology.operations import list_operation_types
from backend.modules.ontology.operations.model_view import load_operational_model
from backend.modules.ontology.relationship_types import list_relationship_types
from backend.modules.ontology.validation_report import build_ontology_validation_report

from .property_merge_reads import PropertyMergeQueryMixin
from .resolution_reads import (
    DECISION_LIMIT_DEFAULT,
    DECISION_LIMIT_MAX,
    ResolutionQueryMixin,
    _resolution_run_payload,
)
from .shared import (
    _entity_type_payload,
    _lookahead_rows,
    _operation_type_payload,
    _page_rows,
    _relationship_type_payload,
    _resolve_workspace,
    _uuid,
    _workspace_payload,
)

# Re-exported: run control imports the run payload from here, which is where it
# lived before the resolution reads moved into their own module.
__all__ = ["QueryOntologyWorkspaceTool", "_extraction_batch_payload", "_resolution_run_payload"]

_LIST_LIMIT_DEFAULT = 10
_LIST_LIMIT_MAX = 200
_LIST_OFFSET_MAX = 1_000_000


def _extraction_batch_payload(batch: OntologyExtractionBatch) -> dict[str, Any]:
    # Import here: the read schema lives in the api layer and drags the
    # admin router graph; only this payload path needs it.
    from backend.api.admin_ontology.extraction_batches.schemas import ExtractionBatchRead

    return ExtractionBatchRead.from_batch(batch).model_dump(mode="json")


class QueryOntologyWorkspaceTool(PropertyMergeQueryMixin, ResolutionQueryMixin, Tool):
    """Read-only access to Ontology workspaces, vocabulary, validation, runs."""

    def __init__(
        self,
        session_factory,
        project_id: uuid.UUID,
        user_id: uuid.UUID | None = None,
        auth_user: AuthUser | None = None,
        fallback_workspace_id: str | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._project_id = project_id
        self._user_id = user_id
        self._auth_user = auth_user
        self._fallback_workspace_id = fallback_workspace_id

    def name(self) -> str:
        return "query_ontology_workspace"

    def is_read_only(self) -> bool:
        return True

    def history_token_budget(self) -> int | None:
        return 10_000

    def paged_collections(self) -> dict[str, PageSpec]:
        carry = (
            "action",
            "workspace_id",
            "include_archived",
            "include_deprecated",
            "include_funnel",
            "stratum",
            "status",
            "target_entity_type",
            "entity_type_name",
        )
        return {
            "rows": PageSpec(path="rows", carry_params=carry),
            "model.objects": PageSpec(path="model.objects", carry_params=carry),
            "model.world_types": PageSpec(path="model.world_types", carry_params=carry),
            "model.actions": PageSpec(path="model.actions", carry_params=carry),
            "model.edges": PageSpec(path="model.edges", carry_params=carry),
        }

    def schema(self) -> dict:
        return {
            "name": self.name(),
            "description": (
                "Read the Data Map: workspaces, the vocabulary (entity "
                "and relationship type definitions), the structural validation "
                "report for the type DAG and operations config, live "
                "extraction/graph status, extraction batches, and "
                "entity-resolution runs, and suggested property-value merges "
                "(list_property_merge_proposals). Actions: list_workspaces, "
                "read_workspace, status, list_entity_types, "
                "list_relationship_types, validate, list_extraction_batches, "
                "list_resolution_runs, get_resolution_run_detail, "
                "list_resolution_decisions, list_operation_types, model. "
                "list_resolution_decisions reads the resolution review band: "
                "the entity pairs a run proposed, with both sides, the "
                "predicted outcome and its confidence. "
                "get_resolution_run_detail reads one run (run_id) with the "
                "diagnostics list_resolution_runs omits, including whether the "
                "activation gate blocked the run (it then merges nothing while "
                "still reporting a terminal status) and how many entities the "
                "embedding frontier was blind to. "
                "list_operation_types reads the action types defined on this "
                "project; model returns the derived operational graph -- "
                "object types, the action types that target them, and the "
                "edges between -- which is what to check after a definition "
                "edit to confirm the change landed where you meant it to."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": [
                            "list_workspaces",
                            "read_workspace",
                            "status",
                            "list_entity_types",
                            "list_relationship_types",
                            "validate",
                            "list_extraction_batches",
                            "list_resolution_runs",
                            "get_resolution_run_detail",
                            "list_resolution_decisions",
                            "list_property_merge_proposals",
                            "list_operation_types",
                            "model",
                        ],
                    },
                    "target_entity_type": {"type": "string"},
                    "entity_type_name": {
                        "type": "string",
                        "description": (
                            "list_resolution_decisions only: restrict the review "
                            "band to one entity type."
                        ),
                    },
                    "run_id": {
                        "type": "string",
                        "description": (
                            "get_resolution_run_detail only: entity-resolution run UUID."
                        ),
                    },
                    "workspace_id": {
                        "type": "string",
                        "description": "Ontology workspace UUID; defaults to the active tab.",
                    },
                    "include_archived": {"type": "boolean"},
                    "include_deprecated": {"type": "boolean"},
                    "include_funnel": {"type": "boolean"},
                    "stratum": {"type": "string", "enum": list(STRATA)},
                    "status": {
                        "type": "string",
                        "description": (
                            "list_extraction_batches: a batch status. "
                            "list_resolution_decisions: a decision status "
                            f"({', '.join(RESOLUTION_DECISION_STATUSES)}); "
                            "defaults to proposed, the open review band."
                        ),
                    },
                    "limit": {"type": "integer"},
                    "offset": {"type": "integer", "minimum": 0},
                },
                "required": ["action"],
            },
        }

    async def execute(self, tool_input: dict) -> Any:
        try:
            return await asyncio.to_thread(self._execute_sync, tool_input)
        except Exception as err:
            return {"error": str(err)}

    def _execute_sync(self, tool_input: dict[str, Any]) -> Any:
        action = str(tool_input.get("action") or "").strip()
        # The review band carries whole entity snapshots, so it pages smaller
        # than the vocabulary listings and refuses a bigger page outright
        # rather than quietly returning fewer rows than asked for.
        if action == "list_resolution_decisions":
            limit = self._limit(
                tool_input, default=DECISION_LIMIT_DEFAULT, maximum=DECISION_LIMIT_MAX
            )
        else:
            limit = self._limit(tool_input)
        offset = self._offset(tool_input)
        if action == "list_workspaces":
            return self._list_workspaces(
                bool(tool_input.get("include_archived")), offset=offset, limit=limit
            )
        if action == "read_workspace":
            return self._read_workspace(self._workspace_id(tool_input))
        if action == "status":
            return self._status(bool(tool_input.get("include_funnel")))
        if action == "list_entity_types":
            return self._list_entity_types(
                include_deprecated=bool(tool_input.get("include_deprecated")),
                stratum=self._stratum(tool_input),
                offset=offset,
                limit=limit,
            )
        if action == "list_relationship_types":
            return self._list_relationship_types(
                bool(tool_input.get("include_deprecated")), offset=offset, limit=limit
            )
        if action == "validate":
            return self._validate()
        if action == "list_extraction_batches":
            return self._list_extraction_batches(
                status=self._status_filter(tool_input),
                limit=limit,
                offset=offset,
            )
        if action == "list_resolution_runs":
            return self._list_resolution_runs(limit=limit, offset=offset)
        if action == "get_resolution_run_detail":
            return self._get_resolution_run_detail(tool_input)
        if action == "list_resolution_decisions":
            return self._list_resolution_decisions(
                status=self._decision_status(tool_input),
                entity_type_name=self._entity_type_name(tool_input),
                limit=limit,
                offset=offset,
            )
        if action == "list_property_merge_proposals":
            return self._list_property_merge_proposals(offset=offset, limit=limit)
        if action == "list_operation_types":
            target = tool_input.get("target_entity_type")
            return self._list_operation_types(
                target_entity_type=str(target).strip() if target else None,
                include_archived=bool(tool_input.get("include_archived")),
                offset=offset,
                limit=limit,
            )
        if action == "model":
            return self._model(offset=offset, limit=limit)
        return {"error": f"unknown action: {action!r}"}

    def _workspace_id(self, tool_input: dict[str, Any]) -> uuid.UUID:
        return _uuid(tool_input.get("workspace_id") or self._fallback_workspace_id, "workspace_id")

    def _stratum(self, tool_input: dict[str, Any]) -> str | None:
        value = tool_input.get("stratum")
        if value is None:
            return None
        if value not in STRATA:
            raise ValueError(f"stratum must be one of {', '.join(STRATA)}")
        return str(value)

    def _status_filter(self, tool_input: dict[str, Any]) -> str | None:
        value = tool_input.get("status")
        if value is None:
            return None
        if value not in BATCH_STATUSES:
            raise ValueError(f"status must be one of {', '.join(sorted(BATCH_STATUSES))}")
        return str(value)

    def _decision_status(self, tool_input: dict[str, Any]) -> str:
        value = tool_input.get("status")
        if value is None:
            return RESOLUTION_DECISION_PROPOSED
        if value not in RESOLUTION_DECISION_STATUSES:
            raise ValueError(
                f"status must be one of {', '.join(sorted(RESOLUTION_DECISION_STATUSES))}"
            )
        return str(value)

    def _entity_type_name(self, tool_input: dict[str, Any]) -> str | None:
        value = tool_input.get("entity_type_name")
        if value is None:
            return None
        if not isinstance(value, str) or not value.strip():
            raise ValueError("entity_type_name must be a non-empty string")
        return value.strip()

    def _limit(
        self,
        tool_input: dict[str, Any],
        *,
        default: int = _LIST_LIMIT_DEFAULT,
        maximum: int = _LIST_LIMIT_MAX,
    ) -> int:
        value = tool_input.get("limit", default)
        if not isinstance(value, int) or value < 1 or value > maximum:
            raise ValueError(f"limit must be an integer between 1 and {maximum}")
        return value

    def _offset(self, tool_input: dict[str, Any]) -> int:
        value = tool_input.get("offset", 0)
        if not isinstance(value, int) or value < 0 or value > _LIST_OFFSET_MAX:
            raise ValueError(f"offset must be an integer between 0 and {_LIST_OFFSET_MAX}")
        return value

    def _require_read_access(self, session) -> Project:
        # Studio reads require the project viewer capability.
        require_project_capabilities(
            session,
            self._project_id,
            self._auth_user,
            "ontology.workspace.read",
            action="read Data Map",
        )
        verify_project_export_controls(
            session,
            self._project_id,
            self._auth_user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )
        project = session.get(Project, self._project_id)
        if project is None:
            raise ValueError("Project not found")
        return project

    def _list_workspaces(
        self, include_archived: bool, *, offset: int, limit: int
    ) -> dict[str, Any]:
        with self._session_factory() as session:
            self._require_read_access(session)
            from backend.modules.ontology.studio import studio_view

            row = studio_view(session, self._project_id, self._auth_user)
            return _page_rows([_workspace_payload(row)], offset=offset, limit=limit)

    def _read_workspace(self, workspace_id: uuid.UUID) -> dict[str, Any]:
        with self._session_factory() as session:
            self._require_read_access(session)
            return _workspace_payload(
                _resolve_workspace(
                    session,
                    self._project_id,
                    workspace_id,
                    self._auth_user,
                )
            )

    def _status(self, include_funnel: bool) -> dict[str, Any]:
        from backend.api.admin_ontology.live_status import build_live_status

        with self._session_factory() as session:
            project = self._require_read_access(session)
            return build_live_status(
                session, project=project, include_funnel=include_funnel
            ).model_dump(mode="json")

    def _list_entity_types(
        self,
        *,
        include_deprecated: bool,
        stratum: str | None,
        offset: int,
        limit: int,
    ) -> dict[str, Any]:
        with self._session_factory() as session:
            project = self._require_read_access(session)
            rows = [
                _entity_type_payload(row)
                for row in list_type_definitions(
                    session,
                    tenant_id=project.tenant_id,
                    project_id=project.id,
                    include_deprecated=include_deprecated,
                )
                if stratum is None or row.stratum == stratum
            ]
            return _page_rows(rows, offset=offset, limit=limit)

    def _list_relationship_types(
        self, include_deprecated: bool, *, offset: int, limit: int
    ) -> dict[str, Any]:
        with self._session_factory() as session:
            project = self._require_read_access(session)
            rows = [
                _relationship_type_payload(row)
                for row in list_relationship_types(
                    session,
                    tenant_id=project.tenant_id,
                    project_id=project.id,
                    include_deprecated=include_deprecated,
                )
            ]
            return _page_rows(rows, offset=offset, limit=limit)

    def _validate(self) -> dict[str, Any]:
        with self._session_factory() as session:
            project = self._require_read_access(session)
            return build_ontology_validation_report(
                session,
                tenant_id=project.tenant_id,
                project_id=project.id,
            )

    def _list_extraction_batches(
        self, *, status: str | None, limit: int, offset: int
    ) -> dict[str, Any]:
        with self._session_factory() as session:
            self._require_read_access(session)
            stmt = (
                select(OntologyExtractionBatch)
                .where(col(OntologyExtractionBatch.project_id) == self._project_id)
                .order_by(col(OntologyExtractionBatch.created_at).desc())
                .offset(offset)
                .limit(limit + 1)
            )
            if status is not None:
                stmt = stmt.where(col(OntologyExtractionBatch.status) == status)
            rows = [_extraction_batch_payload(row) for row in session.scalars(stmt).all()]
            return _lookahead_rows(rows, offset=offset, limit=limit)

    def _list_operation_types(
        self,
        *,
        target_entity_type: str | None,
        include_archived: bool,
        offset: int,
        limit: int,
    ) -> dict[str, Any]:
        with self._session_factory() as session:
            project = self._require_read_access(session)
            rows = [
                _operation_type_payload(row)
                for row in list_operation_types(
                    session,
                    project_id=project.id,
                    tenant_id=project.tenant_id,
                    target_entity_type=target_entity_type,
                    include_archived=include_archived,
                )
            ]
            return _page_rows(rows, offset=offset, limit=limit)

    def _model(self, *, offset: int, limit: int) -> dict[str, Any]:
        """The derived operational graph: object types, actions, and edges.

        Not a stored artefact. It is recomputed from the three definition
        tables on every call, which is what makes it the honest check that a
        definition edit landed where the author meant it to.
        """
        with self._session_factory() as session:
            project = self._require_read_access(session)
            model = load_operational_model(session, project)
            page_model = {key: values[offset : offset + limit] for key, values in model.items()}
            next_offset = offset + limit
            has_more = any(next_offset < len(values) for values in model.values())
            return {
                "object_count": len(model["objects"]),
                "world_type_count": len(model["world_types"]),
                "action_count": len(model["actions"]),
                "edge_count": len(model["edges"]),
                "offset": offset,
                "has_more": has_more,
                "next_offset": next_offset if has_more else None,
                "model": page_model,
            }
