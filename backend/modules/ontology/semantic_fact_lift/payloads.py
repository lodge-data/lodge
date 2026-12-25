"""Payload builders for semantic fact lift outputs."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from backend.models.knowledge.entities import Entity
from backend.modules.ontology.tabular_mapping.common import _json_safe


def semantic_fact_lift_evidence_locator(fact: Entity) -> dict[str, Any] | None:
    tabular = (fact.properties or {}).get("_tabular")
    if not isinstance(tabular, Mapping):
        return None
    locator: dict[str, Any] = {}
    row_key = tabular.get("row_key")
    if row_key:
        locator["row_key"] = str(row_key)
    identity = tabular.get("identity")
    if isinstance(identity, Mapping):
        locator["identity"] = {str(key): _json_safe(value) for key, value in identity.items()}
    transaction_id = tabular.get("source_transaction_id")
    if transaction_id:
        locator["transaction_id"] = str(transaction_id)
    return locator or None


def semantic_fact_lift_evidence_summary(
    fact: Entity,
    *,
    evidence_locator: Mapping[str, Any] | None = None,
) -> str | None:
    locator = evidence_locator or semantic_fact_lift_evidence_locator(fact)
    if not locator:
        return None
    parts: list[str] = []
    row_key = locator.get("row_key")
    if row_key:
        parts.append(f"row {row_key}")
    identity = locator.get("identity")
    if isinstance(identity, Mapping) and identity:
        identity_keys = sorted(
            str(key) for key, value in identity.items() if value not in (None, "")
        )
        if identity_keys:
            parts.append("identity fields " + ", ".join(identity_keys[:4]))
    transaction_id = locator.get("transaction_id")
    if transaction_id:
        parts.append(f"transaction {transaction_id}")
    return "; ".join(parts) or None
