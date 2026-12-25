"""Extraction-batch and resolution-run control for the Ontology Studio.

Moved verbatim out of ``control_tool.py``; run control mirrors the admin route
semantics exactly.
"""

from __future__ import annotations

import uuid
from typing import Any

from backend.core.agent.provenance import provenance_marker
from backend.models.base import utcnow
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_RUN_CANCELLED,
    RESOLUTION_RUN_CANCELLING,
    RESOLUTION_RUN_RUNNING,
    EntityResolutionRun,
)
from backend.models.knowledge.identity_resolution_constants import UNSTARTED_RESOLUTION_RUN_STATUSES
from backend.models.knowledge.ontology_extraction_batches import (
    BATCH_STATUS_CANCELLED,
    BATCH_STATUS_PAUSED,
    BATCH_STATUS_QUEUED,
    BATCH_STATUS_RUNNING,
    BATCH_TERMINAL_STATUSES,
    SCOPE_KIND_SELECTED,
    SCOPE_KINDS,
    OntologyExtractionBatch,
)
from backend.modules.ontology.identity_resolution import create_queued_resolution_run
from backend.modules.ontology.identity_resolution.runs.progress import (
    cancelled_progress_payload,
)
from backend.modules.ontology.identity_resolution.runs.run_events import (
    publish_resolution_run_terminal_event,
)

from .query_tool import _extraction_batch_payload, _resolution_run_payload
from .shared import (
    _dict_field,
    _list_field,
    _ontology_definition_locator,
    _optional_text,
    _require_text,
    _uuid,
)


class OntologyRunActionsMixin:
    _session_factory: Any
    _project_id: uuid.UUID
    _user_id: uuid.UUID | None
    _require_admin_write: Any
    _anchor_workspace: Any
    _record_workspace_action: Any

    def _start_extraction_batch(self, tool_input: dict[str, Any]) -> dict[str, Any]:
        from backend.api.admin_ontology.extraction_batches.schemas import (
            ExtractionBatchConfigInput,
            ExtractionBatchCreate,
            build_config_snapshot,
        )
        from backend.workers.ontology_extraction import enqueue_extraction_batch

        scope_kind = _require_text(tool_input, "scope_kind", max_length=32)
        if scope_kind not in SCOPE_KINDS:
            raise ValueError(f"scope_kind must be one of {', '.join(sorted(SCOPE_KINDS))}")
        config_overrides = _dict_field(tool_input, "config", {})
        body = ExtractionBatchCreate(
            project_id=self._project_id,
            scope_kind=scope_kind,
            document_ids=[
                _uuid(value, "document_ids[]")
                for value in _list_field(tool_input, "document_ids", [])
            ],
            config=(
                ExtractionBatchConfigInput.model_validate(config_overrides)
                if config_overrides
                else None
            ),
        )
        if body.scope_kind == SCOPE_KIND_SELECTED and not body.document_ids:
            raise ValueError("scope_kind 'selected' requires a non-empty document_ids list")
        with self._session_factory() as session:
            project = self._require_admin_write(session)
            workspace = self._anchor_workspace(session, tool_input)
            from sqlmodel import col, select

            active = session.exec(
                select(OntologyExtractionBatch)
                .where(col(OntologyExtractionBatch.project_id) == project.id)
                .where(col(OntologyExtractionBatch.status).notin_(tuple(BATCH_TERMINAL_STATUSES)))
                .limit(1)
            ).first()
            if active is not None:
                return {
                    "error": (
                        f"project already has a non-terminal extraction batch "
                        f"({active.status}); pause, cancel, or let it finish first"
                    )
                }
            batch = OntologyExtractionBatch(
                project_id=project.id,
                tenant_id=project.tenant_id,
                actor_id=self._user_id,
                scope_kind=body.scope_kind,
                document_ids=(
                    [str(doc_id) for doc_id in body.document_ids]
                    if body.scope_kind == SCOPE_KIND_SELECTED
                    else []
                ),
                config=build_config_snapshot(body.config, session, project.tenant_id),
                status=BATCH_STATUS_QUEUED,
            )
            session.add(batch)
            session.flush()
            records = self._record_workspace_action(
                session,
                workspace,
                action="start_extraction_batch",
                target_locator=_ontology_definition_locator(
                    definition_kind="extraction_batch",
                    definition_id=batch.id,
                    name=batch.scope_kind,
                ),
            )
            session.commit()
            session.refresh(batch)
            payload = _extraction_batch_payload(batch)
        enqueue_extraction_batch(batch_id=uuid.UUID(payload["id"]))
        return provenance_marker(
            {"action": "start_extraction_batch", "batch": payload},
            records=records,
        )

    def _pause_extraction_batch(self, tool_input: dict[str, Any]) -> dict[str, Any]:
        return self._flip_extraction_batch(tool_input, action="pause_extraction_batch")

    def _resume_extraction_batch(self, tool_input: dict[str, Any]) -> dict[str, Any]:
        return self._flip_extraction_batch(tool_input, action="resume_extraction_batch")

    def _cancel_extraction_batch(self, tool_input: dict[str, Any]) -> dict[str, Any]:
        return self._flip_extraction_batch(tool_input, action="cancel_extraction_batch")

    def _flip_extraction_batch(self, tool_input: dict[str, Any], *, action: str) -> dict[str, Any]:
        batch_id = _uuid(tool_input.get("batch_id"), "batch_id")
        needs_enqueue = False
        with self._session_factory() as session:
            self._require_admin_write(session)
            workspace = self._anchor_workspace(session, tool_input)
            batch = session.get(OntologyExtractionBatch, batch_id)
            if batch is None or batch.project_id != self._project_id:
                return {"error": f"extraction batch {batch_id} not found"}
            if action == "pause_extraction_batch":
                if batch.status in BATCH_TERMINAL_STATUSES:
                    return {"error": f"cannot pause a {batch.status} batch"}
                if batch.status in {BATCH_STATUS_QUEUED, BATCH_STATUS_RUNNING}:
                    batch.status = BATCH_STATUS_PAUSED
            elif action == "resume_extraction_batch":
                if batch.status != BATCH_STATUS_PAUSED:
                    return {
                        "error": (
                            f"cannot resume a {batch.status} batch; only paused batches resume"
                        )
                    }
                batch.status = BATCH_STATUS_QUEUED
                batch.last_error = None
                needs_enqueue = True
            else:
                if batch.status in BATCH_TERMINAL_STATUSES:
                    if batch.status != BATCH_STATUS_CANCELLED:
                        return {"error": f"cannot cancel a {batch.status} batch"}
                else:
                    batch.status = BATCH_STATUS_CANCELLED
                    batch.completed_at = utcnow()
            session.add(batch)
            records = self._record_workspace_action(
                session,
                workspace,
                action=action,
                target_locator=_ontology_definition_locator(
                    definition_kind="extraction_batch",
                    definition_id=batch.id,
                    name=batch.scope_kind,
                ),
            )
            session.commit()
            session.refresh(batch)
            payload = _extraction_batch_payload(batch)
        if needs_enqueue:
            from backend.workers.ontology_extraction import enqueue_extraction_batch

            enqueue_extraction_batch(batch_id=batch_id)
        return provenance_marker({"action": action, "batch": payload}, records=records)

    def _start_resolution_run(self, tool_input: dict[str, Any]) -> dict[str, Any]:
        from backend.workers.entity_resolution import enqueue_entity_resolution_run

        contract_id = tool_input.get("contract_id")
        entity_type_name = _optional_text(tool_input, "entity_type_name", max_length=64)
        with self._session_factory() as session:
            project = self._require_admin_write(session)
            workspace = self._anchor_workspace(session, tool_input)
            run = create_queued_resolution_run(
                session,
                tenant_id=project.tenant_id,
                project_id=project.id,
                contract_id=_uuid(contract_id, "contract_id") if contract_id else None,
                entity_type_name=entity_type_name,
                actor_id=self._user_id,
                apply_auto_merge=bool(tool_input.get("apply_auto_merge", True)),
                run_to_convergence=bool(tool_input.get("run_to_convergence", True)),
            )
            records = self._record_workspace_action(
                session,
                workspace,
                action="start_resolution_run",
                target_locator=_ontology_definition_locator(
                    definition_kind="resolution_run",
                    definition_id=run.id,
                    name=run.entity_type_name,
                ),
            )
            session.commit()
            session.refresh(run)
            payload = _resolution_run_payload(run)
        enqueue_entity_resolution_run(run_id=uuid.UUID(payload["id"]))
        return provenance_marker(
            {"action": "start_resolution_run", "run": payload},
            records=records,
        )

    def _cancel_resolution_run(self, tool_input: dict[str, Any]) -> dict[str, Any]:
        run_id = _uuid(tool_input.get("run_id"), "run_id")
        with self._session_factory() as session:
            project = self._require_admin_write(session)
            workspace = self._anchor_workspace(session, tool_input)
            # FOR UPDATE serializes against the worker's queued->running flip,
            # matching the admin route's cancel semantics exactly.
            row = session.get(EntityResolutionRun, run_id, with_for_update=True)
            if (
                row is None
                or row.project_id != self._project_id
                or row.tenant_id != project.tenant_id
            ):
                return {"error": f"entity resolution run {run_id} not found"}
            cancelled_now = row.status in UNSTARTED_RESOLUTION_RUN_STATUSES
            if cancelled_now:
                row.status = RESOLUTION_RUN_CANCELLED
                row.completed_at = utcnow()
                row.progress = cancelled_progress_payload()
            elif row.status in (RESOLUTION_RUN_RUNNING, RESOLUTION_RUN_CANCELLING):
                row.status = RESOLUTION_RUN_CANCELLING
            else:
                return {"error": (f"entity resolution run is {row.status} and cannot be cancelled")}
            session.add(row)
            if cancelled_now:
                # Terminal here: a queued run the worker never starts has no
                # other place to announce its cancellation.
                publish_resolution_run_terminal_event(session, run=row)
            records = self._record_workspace_action(
                session,
                workspace,
                action="cancel_resolution_run",
                target_locator=_ontology_definition_locator(
                    definition_kind="resolution_run",
                    definition_id=row.id,
                    name=row.entity_type_name,
                ),
            )
            session.commit()
            session.refresh(row)
            from backend.modules.ontology.identity_resolution.runs.operational_reads import (
                is_model_run,
            )

            return provenance_marker(
                {
                    "action": "cancel_resolution_run",
                    "run": _resolution_run_payload(
                        row, operational_only=is_model_run(session, row)
                    ),
                },
                records=records,
            )
