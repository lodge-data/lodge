"""Deduplicated immutable full-pool inference context for candidate shards."""

from __future__ import annotations

import hashlib
import json
import uuid

from fastapi import HTTPException

from backend.modules.object_storage import get_object_storage, project_storage_scope
from backend.modules.object_storage.base import ObjectNotFoundError
from backend.modules.ontology.identity_resolution.durable_checkpoints import (
    CHECKPOINT_MODEL_INPUT,
    ResolutionCheckpointError,
    ResolutionCheckpointStore,
)


def _scope(identity: dict) -> dict:
    return {
        key: identity[key]
        for key in ("tenant_id", "project_id", "project_branch_id", "model_version")
    }


def context_digest(payload: dict) -> str:
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def validate_input_coverage(pairs, inputs, *, expected_count) -> None:
    try:
        if (
            not isinstance(inputs, list)
            or type(expected_count) is not int
            or len(inputs) != expected_count
        ):
            raise ValueError
        entity_ids = {str(uuid.UUID(item["entity_id"])) for item in inputs}
        if len(entity_ids) != len(inputs):
            raise ValueError
        for pair in pairs:
            left, right = pair.split(":")
            if str(uuid.UUID(left)) not in entity_ids or str(uuid.UUID(right)) not in entity_ids:
                raise ValueError
    except (KeyError, TypeError, ValueError, AttributeError):
        raise HTTPException(
            409, "The saved encoder input context does not cover its candidate inputs"
        ) from None


def freeze_model_inputs(store, *, identity, result) -> dict:
    inputs = result.model_inputs
    count = result.stats.get("embedding_input_count")
    validate_input_coverage(result.pair_keys, inputs, expected_count=count)
    payload = {
        "scope": _scope(identity),
        "results": sorted(inputs, key=lambda item: item["entity_id"]),
    }
    digest = context_digest(payload)
    store.save(kind=CHECKPOINT_MODEL_INPUT, input_digest=digest, payload=payload, row_count=count)
    return {"model_inputs_digest": digest, "model_input_count": count}


def validate_context_payload(candidate, context) -> list[dict]:
    identity = candidate.get("model_input_identity")
    if (
        not isinstance(identity, dict)
        or not isinstance(context, dict)
        or context.get("scope") != _scope(identity)
        or context_digest(context) != candidate.get("model_inputs_digest")
    ):
        raise HTTPException(409, "The saved encoder input context is invalid")
    inputs = context.get("results")
    validate_input_coverage(
        candidate["results"], inputs, expected_count=candidate.get("model_input_count")
    )
    assert isinstance(inputs, list)
    return inputs


def load_model_inputs(store, candidate) -> list[dict]:
    try:
        digest = candidate["model_inputs_digest"]
        context = store.load(kind=CHECKPOINT_MODEL_INPUT, input_digest=digest)
        return validate_context_payload(candidate, context)
    except (KeyError, ValueError):
        raise HTTPException(
            409, "Refresh this run to capture its original encoder inputs"
        ) from None


def read_checkpoint_payload(manifest) -> dict:
    try:
        with project_storage_scope(manifest.tenant_id, manifest.project_id):
            raw = get_object_storage().get(manifest.artifact_key)
        return ResolutionCheckpointStore._decode_artifact(
            raw,
            kind=manifest.checkpoint_kind,
            input_digest=manifest.input_digest,
            expected_sha256=manifest.artifact_sha256,
            expected_row_count=manifest.row_count,
        )
    except (ResolutionCheckpointError, ObjectNotFoundError):
        raise HTTPException(409, "The saved resolution input evidence is unavailable") from None
