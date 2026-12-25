"""Read original consumed inference contexts from immutable candidate artifacts."""

from __future__ import annotations

import uuid

from fastapi import HTTPException
from sqlmodel import col, select

from backend.models.knowledge.entity_resolution_checkpoints import EntityResolutionCheckpoint
from backend.modules.ontology.identity_resolution.candidates.embedding_custody import (
    require_model_input_reads,
)
from backend.modules.ontology.identity_resolution.candidates.embedding_input_floors import (
    require_input_floor,
)
from backend.modules.ontology.identity_resolution.candidates.model_input_checkpoints import (
    read_checkpoint_payload,
    validate_context_payload,
)
from backend.modules.ontology.identity_resolution.candidates.model_input_uses import (
    validate_input_identity,
)
from backend.modules.ontology.identity_resolution.durable_checkpoints import (
    CHECKPOINT_CANDIDATE_INPUT,
    CHECKPOINT_MODEL_INPUT,
)


def require_run_input_reads(
    session, pinned, *, uses, allow_operational=False, operation="read"
) -> set:
    """Batch exact original pointers; retain one full pool and one check per request."""
    input_digests = {use["input_digest"] for use in uses}
    inputs = (
        {
            row.input_digest: row
            for row in session.exec(
                select(EntityResolutionCheckpoint).where(
                    EntityResolutionCheckpoint.checkpoint_kind == CHECKPOINT_CANDIDATE_INPUT,
                    col(EntityResolutionCheckpoint.input_digest).in_(input_digests),
                )
            )
        }
        if uses
        else {}
    )
    candidates = {digest: read_checkpoint_payload(row) for digest, row in inputs.items()}
    referenced = {payload.get("model_inputs_digest") for payload in candidates.values()}
    contexts = (
        {
            row.input_digest: (row, read_checkpoint_payload(row))
            for row in session.exec(
                select(EntityResolutionCheckpoint).where(
                    EntityResolutionCheckpoint.checkpoint_kind == CHECKPOINT_MODEL_INPUT,
                    col(EntityResolutionCheckpoint.input_digest).in_(referenced),
                )
            )
        }
        if referenced
        else {}
    )
    by_consumer: dict[uuid.UUID, list[dict]] = {}
    for use in uses:
        by_consumer.setdefault(use["consumer_id"], []).append(use)
    combined: dict[tuple, dict[tuple, dict]] = {}
    floors: dict[uuid.UUID, set[str]] = {}
    schema_floors: dict[uuid.UUID, set[str]] = {}
    withheld = set()
    for run, config, _version_id, _prefix in pinned:
        own_uses = by_consumer.get(run.id, ())
        if not own_uses:
            # Cycle root summaries inherit all actual consumer checks below.
            if any(use["root_id"] == run.id for use in uses):
                continue
            if allow_operational:
                withheld.add(run.id)
                continue
            raise HTTPException(
                409, "Start a new resolution run to capture its original encoder inputs"
            )
        for use in own_uses:
            identity = use["identity"]
            manifest, payload = inputs.get(use["input_digest"]), candidates.get(use["input_digest"])
            if manifest is None or payload is None:
                raise HTTPException(409, "The original candidate inputs are unavailable")
            if (
                manifest.producer_run_id != use["root_id"]
                or manifest.project_id != run.project_id
                or manifest.tenant_id != run.tenant_id
                or manifest.project_branch_id != run.project_branch_id
                or identity["model_version"] != config.get("embedding_model_version")
                or not isinstance(payload.get("model_input_floor"), list)
                or not isinstance(payload.get("model_input_export_floor"), list)
                or not isinstance(payload.get("model_input_schema_markings"), list)
            ):
                raise HTTPException(409, "The original candidate input scope is invalid")
            validate_input_identity(payload.get("model_input_identity"), identity)
            item = contexts.get(payload.get("model_inputs_digest"))
            if item is None:
                raise HTTPException(409, "The original vector input context is unavailable")
            context_manifest, context = item
            if (
                context_manifest.project_id != run.project_id
                or context_manifest.tenant_id != run.tenant_id
                or context_manifest.project_branch_id != run.project_branch_id
            ):
                raise HTTPException(
                    409, "The original vector input context belongs to another scope"
                )
            entries = validate_context_payload(payload, context)
            key = (run.project_id, run.tenant_id, run.project_branch_id, identity["model_version"])
            collected = combined.setdefault(key, {})
            for entry in entries:
                collected[tuple(sorted(entry.items()))] = entry
            floors.setdefault(run.project_id, set()).update(use["read_tuples"])
            floors[run.project_id].update(payload["model_input_floor"])
            schema_floors.setdefault(run.project_id, set()).update(use["schema_markings"])
            schema_floors[run.project_id].update(payload["model_input_schema_markings"])
            if operation == "export":
                floors[run.project_id].update(use["export_tuples"])
                floors[run.project_id].update(payload["model_input_export_floor"])
    for project, required in floors.items():
        require_input_floor(
            session,
            project_id=project,
            read_tuples=required,
            schema_markings=schema_floors[project],
        )
    for (project, tenant, branch, namespace), deduplicated in combined.items():
        require_model_input_reads(
            session,
            list(deduplicated.values()),
            project_id=project,
            tenant_id=tenant,
            project_branch_id=branch,
            model_version=namespace,
            verify_vectors=False,
            operation=operation,
        )
    return withheld
