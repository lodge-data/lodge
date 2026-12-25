"""Exact inference custody for entity vectors and immutable candidate inputs."""

from __future__ import annotations

import hashlib
import json
import re
import struct
import uuid
from dataclasses import dataclass
from typing import Any, Literal

from fastapi import HTTPException
from sqlmodel import Session, col, select

from backend.core.middleware.principal_context import get_access_principal
from backend.models.modeling.serving import ModelInferenceRequest
from backend.modules.modeling.inference_response import read_saved_response
from backend.modules.modeling.serving_intents import require_serving_intent
from backend.modules.object_storage import get_object_storage, project_storage_scope

_NAMESPACE = re.compile(r"model-asset-([0-9a-f-]{36})-([0-9a-f]{12})\Z")
_REFRESH = "Refresh the encoder inputs before using this saved resolution result"


@dataclass(frozen=True)
class CapturedAnnNeighbors:
    rows: list[Any]
    model_inputs: list[dict]


def vector_digest(vector: list[float]) -> str:
    """Match PostgreSQL vector_send, including its dimension/reserved header."""
    return hashlib.sha256(struct.pack(f">hh{len(vector)}f", len(vector), 0, *vector)).hexdigest()


def context_from_row(row) -> dict:
    return {
        "entity_id": str(row.input_entity_id),
        "request_id": str(row.input_request_id) if row.input_request_id else None,
        "rendered_hash": row.input_rendered_hash,
        "vector_sha256": row.input_vector_sha256,
        "project_branch_id": str(row.input_branch_id) if row.input_branch_id else None,
    }


def require_contract_model_inputs(
    session: Session,
    *,
    run,
    contract,
    model_inputs,
    captured_read_tuples=(),
    captured_schema_markings=(),
    verify_vectors: bool = True,
) -> dict:
    from backend.modules.ontology.identity_resolution.candidates.model_asset_encoder import (
        MODEL_REQUESTER_KEY,
        model_asset_reader,
    )

    config = contract.splink_blocking_config or {}
    with model_asset_reader(
        session,
        config,
        actor_id=run.created_by,
        project_id=run.project_id,
        requester_authority=(run.metadata_json or {}).get(MODEL_REQUESTER_KEY),
        contract_id=contract.id,
        contract_version=contract.version,
    ) as (reader, _):
        from backend.modules.ontology.identity_resolution.candidates.embedding_input_floors import (
            require_input_floor,
        )

        require_input_floor(
            reader,
            project_id=run.project_id,
            read_tuples=captured_read_tuples,
            schema_markings=captured_schema_markings,
        )
        return require_model_input_reads(
            reader,
            model_inputs,
            project_id=run.project_id,
            tenant_id=run.tenant_id,
            project_branch_id=getattr(run, "project_branch_id", None),
            model_version=str(config.get("embedding_model_version") or ""),
            verify_vectors=verify_vectors,
        )


def require_model_input_reads(
    session: Session,
    model_inputs: list[dict] | None,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    project_branch_id: uuid.UUID | None,
    model_version: str,
    verify_vectors: bool = True,
    operation: Literal["read", "export"] = "read",
) -> dict:
    """Read each exact consumed batch once as the current person, never its creator."""
    principal = get_access_principal()
    if principal is None:
        raise HTTPException(403, "The saved encoder inputs require their current reader")
    namespace = _NAMESPACE.fullmatch(model_version)
    if namespace is None or not isinstance(model_inputs, list):
        raise HTTPException(409, _REFRESH)
    try:
        request_ids = {uuid.UUID(item["request_id"]) for item in model_inputs}
        version_id = uuid.UUID(namespace[1])
    except (KeyError, TypeError, ValueError):
        raise HTTPException(409, _REFRESH) from None
    if not request_ids:
        return {"read_tuples": [], "export_tuples": [], "schema_markings": []}
    requests = {
        row.id: row
        for row in session.exec(
            select(ModelInferenceRequest).where(col(ModelInferenceRequest.id).in_(request_ids))
        )
    }
    by_request: dict[uuid.UUID, list[dict]] = {}
    floor: dict[str, set] = {"read_tuples": set(), "export_tuples": set(), "schema_markings": set()}
    for item in model_inputs:
        by_request.setdefault(uuid.UUID(item["request_id"]), []).append(item)
    for request_id, inputs in by_request.items():
        request = requests.get(request_id)
        if (
            request is None
            or request.status != "succeeded"
            or request.project_id != project_id
            or request.tenant_id != tenant_id
            or request.project_branch_id != project_branch_id
            or request.model_version_id != version_id
            or any(
                item.get("project_branch_id")
                != (str(project_branch_id) if project_branch_id else None)
                for item in inputs
            )
        ):
            raise HTTPException(409, _REFRESH)
        if not verify_vectors:
            # The immutable candidate artifact already binds these requests to its
            # consumed vectors. Disclosure needs their live canonical source floor.
            evidence = require_serving_intent(session, request)
            for name in floor:
                floor[name].update(evidence.get(name, ()))
            continue
        response = read_saved_response(session, request)
        with project_storage_scope(tenant_id, project_id):
            raw = get_object_storage().get(request.input_object_key)
        if hashlib.sha256(raw).hexdigest() != request.input_sha256:
            raise HTTPException(409, "The saved encoder input evidence is invalid")
        try:
            payload = json.loads(raw)
            rows, refs = payload["rows"], payload["source_refs"]
            if not (len(rows) == len(refs) == len(response.predictions) == request.row_count):
                raise ValueError
            captured = {
                (
                    str(ref["asset_id"]),
                    hashlib.sha256(row["text"].encode()).hexdigest(),
                    vector_digest(prediction["embedding"]),
                )
                for row, ref, prediction in zip(rows, refs, response.predictions, strict=True)
                if ref["asset_kind"] == "entity" and isinstance(ref["properties"], list)
            }
            if any(
                (item["entity_id"], item["rendered_hash"], item["vector_sha256"]) not in captured
                for item in inputs
            ):
                raise ValueError
        except (KeyError, TypeError, ValueError, AttributeError, struct.error, UnicodeError):
            raise HTTPException(409, _REFRESH) from None
        evidence = require_serving_intent(session, request)
        for name in floor:
            floor[name].update(evidence.get(name, ()))
    if operation == "export":
        from backend.modules.ontology.identity_resolution.candidates.embedding_input_floors import (
            require_input_floor,
        )

        require_input_floor(session, project_id=project_id, read_tuples=floor["export_tuples"])
    return {name: sorted(values) for name, values in floor.items()}
