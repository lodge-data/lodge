"""Governed model inference capability shared by agents and App Workspaces."""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

from backend.core.agent.contracts import Tool
from backend.core.agent.permissions import ToolPreview
from backend.core.agent.provenance import provenance_marker, record_agent_action
from backend.core.authz.capabilities import Capability
from backend.core.authz.resolver import resolve_project_authz
from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.models.modeling.serving import ModelDeployment
from backend.modules.assets import AssetKind
from backend.modules.modeling.inference import (
    ModelInferenceError,
    admit_inference,
    execute_inference,
)


class InferModelTool(Tool):
    """Run one released live model under its normal quota and evidence controls."""

    def __init__(
        self,
        session_factory: Any,
        project_id: uuid.UUID,
        *,
        user_id: uuid.UUID,
        auth_user: Any,
    ) -> None:
        self._session_factory = session_factory
        self._project_id = project_id
        self._user_id = user_id
        self._auth_user = auth_user

    def name(self) -> str:
        return "infer_model"

    def schema(self) -> dict[str, Any]:
        return {
            "name": self.name(),
            "description": (
                "Run a ready Lodge model deployment. The same live-inference budget, "
                "quota, permissions, idempotency, evidence, and cost controls apply."
            ),
            "parameters": {
                "type": "object",
                "required": ["deployment_id", "idempotency_key", "rows"],
                "properties": {
                    "deployment_id": {
                        "type": "string",
                        "format": "uuid",
                        "description": "Ready deployment from this project.",
                    },
                    "idempotency_key": {
                        "type": "string",
                        "minLength": 1,
                        "maxLength": 128,
                    },
                    "rows": {
                        "type": "array",
                        "minItems": 1,
                        "maxItems": 100000,
                        "items": {"type": "object"},
                    },
                },
                "additionalProperties": False,
            },
        }

    def mutation_kind(self, tool_input: dict[str, Any]) -> str:
        return "model_inference"

    def preview(self, tool_input: dict[str, Any]) -> ToolPreview:
        rows = tool_input.get("rows")
        row_count = len(rows) if isinstance(rows, list) else 0
        deployment_id = str(tool_input.get("deployment_id") or "unknown")
        idempotency_key = str(tool_input.get("idempotency_key") or "unspecified")
        row_label = "row" if row_count == 1 else "rows"
        return ToolPreview(
            summary=f"Run live model inference for {row_count:,} {row_label}",
            subject=f"model-deployment:{deployment_id}",
            details=[
                ("deployment", deployment_id),
                ("rows", f"{row_count:,}"),
                ("idempotency key", idempotency_key),
            ],
            reversible=False,
        )

    async def execute(self, tool_input: dict[str, Any]) -> Any:
        return await asyncio.to_thread(self._execute_sync, tool_input)

    def _execute_sync(self, tool_input: dict[str, Any]) -> dict[str, Any]:
        try:
            deployment_id = uuid.UUID(str(tool_input.get("deployment_id") or ""))
        except ValueError as exc:
            raise ModelInferenceError(
                "deployment_id_invalid", "deployment_id must be a UUID"
            ) from exc
        idempotency_key = tool_input.get("idempotency_key")
        if not isinstance(idempotency_key, str) or not 1 <= len(idempotency_key) <= 128:
            raise ModelInferenceError(
                "idempotency_key_invalid",
                "idempotency_key must contain between 1 and 128 characters",
            )
        rows = tool_input.get("rows")
        if (
            not isinstance(rows, list)
            or not 1 <= len(rows) <= 100_000
            or any(not isinstance(row, dict) for row in rows)
        ):
            raise ModelInferenceError(
                "inference_rows_invalid", "rows must be a non-empty list of objects"
            )
        with self._session_factory() as session:
            deployment = visible_scoped_row_or_none(session, ModelDeployment, deployment_id)
            authz = resolve_project_authz(session, self._project_id, self._auth_user)
            if (
                deployment is None
                or deployment.project_id != self._project_id
                or authz is None
                or not authz.can(Capability.MODEL_INFER)
            ):
                raise ModelInferenceError(
                    "deployment_not_found", "Deployment not found", status_code=404
                )
            admission = admit_inference(
                session,
                deployment_id=deployment.id,
                actor_id=self._user_id,
                idempotency_key=idempotency_key,
                rows=rows,
            )
            provenance_records = int(
                record_agent_action(
                    session,
                    context=self._invocation_context,
                    target_kind=AssetKind.MODEL,
                    target_id=deployment.model_id,
                    action=self.name(),
                    tenant_id=deployment.tenant_id,
                    user_id=self._user_id,
                    extra={
                        "deployment_id": str(deployment.id),
                        "request_id": str(admission.request_id),
                        "idempotency_key": idempotency_key,
                        "row_count": len(rows),
                    },
                )
            )
            session.commit()
        result = admission.replay or execute_inference(admission.request_id)
        payload = result.model_dump(mode="json")
        return (
            provenance_marker(payload, records=provenance_records)
            if provenance_records
            else payload
        )


__all__ = ["InferModelTool"]
