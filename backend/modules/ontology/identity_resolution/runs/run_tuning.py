"""Audited runtime tuning for a durable resolution cycle."""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session

from backend.models.knowledge.identity_resolution import (
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.modules.ontology.identity_resolution.contracts_blocking import (
    validate_blocking_config,
)

RUNTIME_TUNING_KEY = "runtime_tuning"


def validated_runtime_blocking_settings(
    *,
    contract: EntityResolutionContract,
    embedding_reservoir_ceiling: int,
) -> dict[str, Any]:
    """Apply one run-local ceiling and validate it against the pinned contract."""

    settings = dict(contract.splink_blocking_config or {})
    if "embedding_ann" not in (settings.get("blocking_rules") or []):
        raise ValueError("runtime embedding reservoir tuning requires embedding_ann blocking")
    settings["embedding_reservoir_ceiling"] = embedding_reservoir_ceiling
    validate_blocking_config(settings)
    return settings


def effective_run_blocking_settings(
    session: Session,
    *,
    run: EntityResolutionRun,
    contract: EntityResolutionContract,
) -> dict[str, Any]:
    """Resolve effective settings from the immutable contract plus root-run tuning."""

    root = _cycle_root_run(session, run=run)
    tuning = dict((root.metadata_json or {}).get(RUNTIME_TUNING_KEY) or {})
    reservoir_ceiling = tuning.get("embedding_reservoir_ceiling")
    if reservoir_ceiling is None:
        return dict(contract.splink_blocking_config or {})
    if isinstance(reservoir_ceiling, bool) or not isinstance(reservoir_ceiling, int):
        raise ValueError("runtime embedding_reservoir_ceiling must be an integer")
    return validated_runtime_blocking_settings(
        contract=contract,
        embedding_reservoir_ceiling=reservoir_ceiling,
    )


def _cycle_root_run(session: Session, *, run: EntityResolutionRun) -> EntityResolutionRun:
    cycle = dict((run.metadata_json or {}).get("resolution_cycle") or {})
    raw_root_id = cycle.get("cycle_run_id")
    if not raw_root_id:
        return run
    try:
        root_id = uuid.UUID(str(raw_root_id))
    except ValueError as exc:
        raise ValueError("resolution child run has an invalid cycle_run_id") from exc
    root = session.get(EntityResolutionRun, root_id)
    if root is None:
        raise ValueError(f"resolution cycle root {root_id} does not exist")
    if (
        root.project_id != run.project_id
        or root.tenant_id != run.tenant_id
        or root.contract_id != run.contract_id
    ):
        raise ValueError("resolution child run does not match its cycle root scope")
    return root
