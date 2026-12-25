"""Immutable associations between actual consumers and their adopted ANN inputs."""

from __future__ import annotations

import uuid

from fastapi import HTTPException

from backend.modules.ontology.identity_resolution.candidates.model_input_checkpoints import (
    context_digest,
)
from backend.modules.ontology.identity_resolution.durable_checkpoints import (
    CHECKPOINT_MODEL_INPUT_USE,
)


def input_identity(run, contract, root_run_id) -> dict:
    return {
        "run_id": str(run.id),
        "root_run_id": str(root_run_id),
        "contract_id": str(contract.id),
        "contract_version": contract.version,
        "project_id": str(run.project_id),
        "tenant_id": str(run.tenant_id) if run.tenant_id else None,
        "project_branch_id": str(getattr(run, "project_branch_id", None))
        if getattr(run, "project_branch_id", None)
        else None,
        "model_version": contract.splink_blocking_config["embedding_model_version"],
    }


def validate_input_identity(saved, expected) -> None:
    if not isinstance(saved, dict):
        raise HTTPException(409, "The original candidate inputs are unavailable")
    try:
        uuid.UUID(saved["run_id"])
        if {key: value for key, value in saved.items() if key != "run_id"} != {
            key: value for key, value in expected.items() if key != "run_id"
        }:
            raise ValueError
    except (KeyError, ValueError, TypeError):
        raise HTTPException(
            409, "The original candidate inputs belong to another run scope"
        ) from None


def save_input_use(store, *, run, contract, input_digest, floor) -> None:
    payload = {
        "results": [
            {
                "identity": input_identity(run, contract, store.run_id),
                "input_digest": input_digest,
                "read_tuples": sorted(set(floor["read_tuples"])),
                "export_tuples": sorted(set(floor["export_tuples"])),
                "schema_markings": sorted(set(floor["schema_markings"])),
            }
        ],
    }
    # A later actual use under a stronger floor creates another immutable receipt;
    # retries cannot overwrite the requirements of an earlier consumption.
    store.save(
        kind=CHECKPOINT_MODEL_INPUT_USE,
        input_digest=context_digest(payload),
        payload=payload,
        row_count=1,
        metadata={"run_id": str(run.id)},
    )
