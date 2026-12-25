"""Preview and queue bounded output repairs through the materialization lifecycle."""

import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, model_validator

from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import get_session, parse_actor
from backend.api.tabular_ontology.common import _mapping_or_404
from backend.api.tabular_ontology.mappings import (
    _dispatch_materialization_runs,
    _materialization_run_read,
    _queue_standing,
)
from backend.core.auth.base import AuthUser
from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRunRead
from backend.modules.ontology.projection.async_runs import (
    POST_COMMIT_MATERIALIZATION_DISPATCHES,
    enqueue_materialization_run,
)
from backend.modules.ontology.tabular_mapping.materialization.cache_repair import (
    cache_repair_baseline,
)
from backend.modules.ontology.tabular_mapping.output_repair_plan import (
    enqueue_repair,
    fingerprint,
    latest_run,
    preview_repair,
    require_scope,
)

router = APIRouter()


class RepairRequest(BaseModel):
    kind: Literal["undated", "cache", "summaries"] = "undated"
    ordinals: list[int] = Field(default_factory=list, max_length=1000)
    summaries: dict[str, Literal["mean", "sum", "min", "max", "count", "first", "latest"]] = Field(
        default_factory=dict, max_length=1000
    )
    preview_token: str | None = None
    resume_run_id: uuid.UUID | None = None
    undo_run_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def one_action(self):
        if self.resume_run_id and self.undo_run_id:
            raise ValueError("Choose resume or restore, not both.")
        if self.kind == "cache" and (self.resume_run_id or self.undo_run_id or self.ordinals):
            raise ValueError("Fast-read repairs do not change relationship dates.")
        if self.summaries and self.kind != "summaries":
            raise ValueError("Summary choices require a summary repair.")
        if self.kind == "summaries" and self.ordinals:
            raise ValueError("Summary repairs do not change relationship dates.")
        return self


def _cache_preview(session, mapping, table):
    require_scope(mapping, table)
    parent = latest_run(session, mapping)
    cache_repair_baseline(session, parent, mapping=mapping, datatable=table)
    token = fingerprint(
        [
            mapping.mapping_config,
            str(mapping.updated_at),
            str(parent.id),
            str(table.live_transaction_id),
            str(table.updated_at),
        ]
    )
    return {"token": token, "bundles": 0, "relationships": 0, "kind": "cache"}


@router.post("/ontology/tabular/mappings/{mapping_id}/repair-preview")
def preview_mapping_output_repair(
    mapping_id: uuid.UUID,
    body: RepairRequest,
    user: AuthUser = Depends(require_tenant_capability("tenant.ontology.manage")),
):
    with get_session() as session:
        mapping, table, _project = _mapping_or_404(session, mapping_id=mapping_id, user=user)
        try:
            if body.kind == "cache":
                return _cache_preview(session, mapping, table)
            if body.kind == "summaries":
                from backend.modules.ontology.tabular_mapping.summary_repair import (
                    preview_summaries,
                )

                plan, token = preview_summaries(
                    session, mapping=mapping, table=table, summaries=body.summaries
                )
            else:
                plan, token = preview_repair(
                    session, mapping=mapping, table=table, ordinals=body.ordinals
                )
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {
            "token": token,
            "bundles": plan["bundles"],
            "relationships": plan["relationships"],
            "kind": body.kind,
        }


@router.post(
    "/ontology/tabular/mappings/{mapping_id}/repair-runs",
    response_model=TabularOntologyMaterializationRunRead,
)
def create_mapping_output_repair(
    mapping_id: uuid.UUID,
    body: RepairRequest,
    user: AuthUser = Depends(require_tenant_capability("tenant.ontology.manage")),
):
    with get_session() as session:
        mapping, table, _project = _mapping_or_404(session, mapping_id=mapping_id, user=user)
        try:
            if body.kind == "cache":
                preview = _cache_preview(session, mapping, table)
                if preview["token"] != body.preview_token:
                    raise ValueError("Review a fresh preview before repairing fast reads.")
                run = enqueue_materialization_run(
                    session,
                    mapping=mapping,
                    datatable=table,
                    tenant_id=mapping.tenant_id,
                    actor_id=parse_actor(user),
                    cache_repair_only=True,
                )
            else:
                run = enqueue_repair(
                    session,
                    mapping=mapping,
                    table=table,
                    actor_id=parse_actor(user),
                    ordinals=body.ordinals,
                    summaries=body.summaries if body.kind == "summaries" else None,
                    token=body.preview_token,
                    resume_run_id=body.resume_run_id,
                    undo_run_id=body.undo_run_id,
                )
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        session.commit()
        session.refresh(run)
        result = _materialization_run_read(run, standing=_queue_standing(session, run))
        pending = session.info.pop(POST_COMMIT_MATERIALIZATION_DISPATCHES, set())
    _dispatch_materialization_runs(pending)
    return result
