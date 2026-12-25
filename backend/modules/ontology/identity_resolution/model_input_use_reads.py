"""Resolve trusted actual consumers without public run metadata granting authority."""

from __future__ import annotations

import uuid

from fastapi import HTTPException
from sqlmodel import col, select

from backend.models.knowledge.entity_resolution_checkpoints import EntityResolutionCheckpoint
from backend.models.knowledge.identity_resolution import EntityResolutionRun
from backend.modules.ontology.identity_resolution.candidates.model_input_checkpoints import (
    context_digest,
    read_checkpoint_payload,
)
from backend.modules.ontology.identity_resolution.durable_checkpoints import (
    CHECKPOINT_MODEL_INPUT_USE,
)


def collect_input_uses(session, runs) -> tuple[list[dict], list[EntityResolutionRun]]:
    requested = {run.id: run for run in runs}
    roots = {}
    for run in runs:
        raw = ((run.metadata_json or {}).get("resolution_cycle") or {}).get("cycle_run_id")
        try:
            roots[run.id] = uuid.UUID(str(raw)) if raw else run.id
        except ValueError:
            raise HTTPException(409, "The saved resolution cycle is unavailable") from None
    manifests = session.exec(
        select(EntityResolutionCheckpoint).where(
            EntityResolutionCheckpoint.checkpoint_kind == CHECKPOINT_MODEL_INPUT_USE,
            col(EntityResolutionCheckpoint.producer_run_id).in_(set(roots.values())),
        )
    ).all()
    uses = []
    for manifest in manifests:
        payload = read_checkpoint_payload(manifest)
        try:
            if context_digest(payload) != manifest.input_digest or len(payload["results"]) != 1:
                raise ValueError
            use = payload["results"][0]
            identity = use["identity"]
            consumer_id = uuid.UUID(identity["run_id"])
            root_id = uuid.UUID(identity["root_run_id"])
            if root_id != manifest.producer_run_id:
                raise ValueError
            if root_id not in requested and consumer_id not in requested:
                continue
            if (
                identity["project_id"] != str(manifest.project_id)
                or identity["tenant_id"]
                != (str(manifest.tenant_id) if manifest.tenant_id else None)
                or identity["project_branch_id"]
                != (str(manifest.project_branch_id) if manifest.project_branch_id else None)
                or not isinstance(use["read_tuples"], list)
                or not isinstance(use["export_tuples"], list)
                or not isinstance(use["schema_markings"], list)
            ):
                raise ValueError
            uses.append({**use, "consumer_id": consumer_id, "root_id": root_id})
        except (KeyError, TypeError, ValueError):
            raise HTTPException(
                409, "The original encoder consumption evidence is invalid"
            ) from None
    consumers = (
        {
            row.id: row
            for row in session.exec(
                select(EntityResolutionRun).where(
                    col(EntityResolutionRun.id).in_(
                        {
                            identity
                            for use in uses
                            for identity in (use["consumer_id"], use["root_id"])
                        }
                    ),
                )
            )
        }
        if uses
        else {}
    )
    for use in uses:
        row = consumers.get(use["consumer_id"])
        root = consumers.get(use["root_id"])
        identity = use["identity"]
        if row is None or root is None:
            raise HTTPException(409, "The original encoder consumer is unavailable")
        actual_root = ((row.metadata_json or {}).get("resolution_cycle") or {}).get("cycle_run_id")
        if (
            root.project_id != row.project_id
            or root.tenant_id != row.tenant_id
            or root.project_branch_id != row.project_branch_id
            or (str(actual_root) if actual_root else str(row.id)) != str(use["root_id"])
            or row.project_id != uuid.UUID(identity["project_id"])
            or row.tenant_id
            != (uuid.UUID(identity["tenant_id"]) if identity["tenant_id"] else None)
            or row.project_branch_id
            != (uuid.UUID(identity["project_branch_id"]) if identity["project_branch_id"] else None)
            or str(row.contract_id) != identity["contract_id"]
            or row.contract_version != identity["contract_version"]
        ):
            raise HTTPException(409, "The original encoder consumer scope is invalid")
    return uses, [consumers[identity] for identity in {use["consumer_id"] for use in uses}]
