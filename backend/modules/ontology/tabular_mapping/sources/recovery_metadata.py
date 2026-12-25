"""Shared metadata contract for exact tabular source recovery."""

from __future__ import annotations

import uuid
from typing import Any

SOURCE_RECOVERY_METADATA_KEY = "_source_recovery"
EXACT_SOURCE_RECOVERY_MODES = frozenset({"ontology_provenance_snapshot"})


def recovery_proof_old_transaction_id(
    mapping_config: dict[str, Any] | None,
    *,
    current_live_transaction_id: uuid.UUID | None,
) -> uuid.UUID | None:
    recovery = (mapping_config or {}).get(SOURCE_RECOVERY_METADATA_KEY)
    if not isinstance(recovery, dict):
        return current_live_transaction_id
    if recovery.get("mode") not in EXACT_SOURCE_RECOVERY_MODES:
        return current_live_transaction_id
    if recovery.get("new_transaction_id") != (
        str(current_live_transaction_id) if current_live_transaction_id else None
    ):
        return current_live_transaction_id
    old_transaction_id = recovery.get("old_transaction_id")
    if not old_transaction_id:
        return current_live_transaction_id
    try:
        return uuid.UUID(str(old_transaction_id))
    except ValueError:
        return current_live_transaction_id


def optional_uuid(value: Any) -> uuid.UUID | None:
    if not value:
        return None
    try:
        return uuid.UUID(str(value))
    except ValueError:
        return None


__all__ = [
    "EXACT_SOURCE_RECOVERY_MODES",
    "SOURCE_RECOVERY_METADATA_KEY",
    "optional_uuid",
    "recovery_proof_old_transaction_id",
]
