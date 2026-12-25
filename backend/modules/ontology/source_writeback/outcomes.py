"""Structured source write-back outcomes and refusal formatting."""

from __future__ import annotations

import uuid
from typing import Any

from backend.models.tables.source_writebacks import STATUS_CONFLICT_REFUSED
from backend.modules.ontology.source_writeback.addressing import WriterCall
from backend.modules.ontology.source_writeback.plan import PlannedSource, PropertyPlan
from backend.modules.ontology.source_writeback.settings import value_key


def build_outcome(
    plan: PropertyPlan,
    planned: PlannedSource,
    status: str,
    *,
    reason: str | None = None,
    call: WriterCall | None = None,
    current: dict[str, Any] | None = None,
    ledger_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    known, source_value = planned.source.config.source_value(plan.lodge_value)
    ordered = sorted(call.locations.items(), key=lambda item: item[1]) if call is not None else []
    locations = [loc for _, loc in ordered]
    location_urls = (
        [call.location_urls[column] for column, _ in ordered if column in call.location_urls]
        if call is not None
        else []
    )
    outcome: dict[str, Any] = {
        "property": plan.property_name,
        "mapping_id": str(planned.mapping.id),
        "mapping_name": planned.mapping.name,
        "status": status,
        "message": reason,
        "locations": locations,
        "lodge_value": plan.lodge_value,
        "source_value": source_value if known else None,
        "read_value": planned.source.read_value,
        "source_current_values": sorted({value_key(value) for value in (current or {}).values()}),
        "writeback_id": str(ledger_id) if ledger_id is not None else None,
    }
    if location_urls:
        outcome["location_urls"] = location_urls
    if planned.on_branch:
        outcome["deferred_on_branch"] = True
    return outcome


def refusal_message(refused: list[dict[str, Any]], failed_undo: list[str]) -> str:
    parts = []
    for outcome in refused:
        where = f" at {', '.join(outcome['locations'])}" if outcome["locations"] else ""
        if outcome["status"] == STATUS_CONFLICT_REFUSED:
            current = ", ".join(outcome["source_current_values"]) or "(blank)"
            parts.append(
                f"{outcome['property']!r}{where} changed in the source after Lodge read it: the "
                f"source now holds {current}, your edit is {value_key(outcome['lodge_value'])!r}. "
                "Review both values, then edit again."
            )
        else:
            parts.append(
                f"{outcome['property']!r} cannot be written to its source{where}: "
                f"{outcome['message']}"
            )
    message = " ".join(parts)
    if failed_undo:
        message += (
            " Source cells this edit had already written could not be put back and now differ "
            f"from Lodge: {'; '.join(failed_undo)}."
        )
    return message


__all__ = ["build_outcome", "refusal_message"]
