"""Freeze consumed M2 inference contexts with ordinary candidate checkpoints."""

from __future__ import annotations

from typing import Any, Callable

from fastapi import HTTPException
from sqlmodel import Session

from backend.modules.ontology.identity_resolution.candidates.embedding_custody import (
    require_contract_model_inputs,
)
from backend.modules.ontology.identity_resolution.candidates.model_asset_encoder import (
    uses_model_asset,
)
from backend.modules.ontology.identity_resolution.candidates.model_input_checkpoints import (
    freeze_model_inputs,
    load_model_inputs,
)
from backend.modules.ontology.identity_resolution.candidates.model_input_uses import (
    input_identity,
    save_input_use,
    validate_input_identity,
)
from backend.modules.ontology.identity_resolution.candidates.partition_checkpoint_codec import (
    ResolutionPartitionCheckpointError,
    json_value,
)
from backend.modules.ontology.identity_resolution.durable_checkpoints import (
    CHECKPOINT_CANDIDATE_INPUT,
    ResolutionCheckpointStore,
)


def _is_model_input(contract, lane: str) -> bool:
    return lane == "embedding_ann" and uses_model_asset(contract.splink_blocking_config or {})


def _require_payload(session, payload, *, store, digest, run, contract, lane) -> None:
    if not _is_model_input(contract, lane):
        return
    if (
        payload is None
        or store is None
        or not isinstance(payload.get("model_input_floor"), list)
        or not isinstance(payload.get("model_input_export_floor"), list)
        or not isinstance(payload.get("model_input_schema_markings"), list)
    ):
        raise HTTPException(
            409, "Refresh this resolution run to capture its original encoder inputs"
        )
    validate_input_identity(
        payload.get("model_input_identity"), input_identity(run, contract, store.run_id)
    )
    floor = require_contract_model_inputs(
        session,
        run=run,
        contract=contract,
        model_inputs=load_model_inputs(store, payload),
        captured_read_tuples=payload["model_input_floor"],
        captured_schema_markings=payload["model_input_schema_markings"],
        verify_vectors=False,
    )
    floor["read_tuples"] = sorted(set(floor["read_tuples"]) | set(payload["model_input_floor"]))
    floor["export_tuples"] = sorted(
        set(floor["export_tuples"]) | set(payload["model_input_export_floor"])
    )
    floor["schema_markings"] = sorted(
        set(floor["schema_markings"]) | set(payload["model_input_schema_markings"])
    )
    save_input_use(store, run=run, contract=contract, input_digest=digest, floor=floor)


def require_saved_candidate_inputs(session, store, digest, *, run, contract, lane) -> None:
    if _is_model_input(contract, lane):
        payload = (
            store.load(kind=CHECKPOINT_CANDIDATE_INPUT, input_digest=digest) if store else None
        )
        _require_payload(
            session, payload, store=store, digest=digest, run=run, contract=contract, lane=lane
        )


def candidate_input(
    store: ResolutionCheckpointStore | None,
    digest: str,
    build_pair_result: Callable[[], Any],
    *,
    session: Session,
    run,
    contract,
    lane: str,
) -> tuple[list[str], dict[str, Any]] | None:
    payload = store.load(kind=CHECKPOINT_CANDIDATE_INPUT, input_digest=digest) if store else None
    if payload is None:
        result = build_pair_result()
        if result is None:
            return None
        payload = {"results": result.pair_keys, "stats": json_value(result.stats)}
        if _is_model_input(contract, lane):
            if store is None:
                raise HTTPException(409, "Model resolution requires durable input checkpoints")
            payload.update(
                model_input_identity=input_identity(run, contract, store.run_id),
                model_input_floor=result.model_input_floor,
                model_input_export_floor=result.model_input_export_floor,
                model_input_schema_markings=result.model_input_schema_markings,
                **freeze_model_inputs(
                    store, identity=input_identity(run, contract, store.run_id), result=result
                ),
            )
        if store is not None:
            store.save(
                kind=CHECKPOINT_CANDIDATE_INPUT,
                input_digest=digest,
                payload=payload,
                row_count=len(result.pair_keys),
                metadata={"run_id": str(run.id), "lane": lane},
            )
            payload = store.load(kind=CHECKPOINT_CANDIDATE_INPUT, input_digest=digest)
    if payload is None:
        raise ResolutionPartitionCheckpointError("candidate input checkpoint is missing")
    _require_payload(
        session, payload, store=store, digest=digest, run=run, contract=contract, lane=lane
    )
    pairs, stats = payload.get("results"), payload.get("stats")
    if not isinstance(pairs, list) or not isinstance(stats, dict):
        raise ResolutionPartitionCheckpointError("candidate input checkpoint is invalid")
    import uuid

    try:
        for pair in pairs:
            left, right = pair.split(":")
            uuid.UUID(left)
            uuid.UUID(right)
    except (AttributeError, TypeError, ValueError) as exc:
        raise ResolutionPartitionCheckpointError("candidate input pair is invalid") from exc
    return pairs, stats
