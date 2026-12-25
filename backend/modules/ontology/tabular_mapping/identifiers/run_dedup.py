"""Bounded claim deduplication and observation of unchanged claim IDs."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any
from uuid import UUID

from sqlmodel import Session

from backend.modules.ontology.tabular_mapping.identifiers.persistence import (
    KIND_IDENTIFIER_CLAIM_ID,
    identifier_claim_logical_key,
    identifier_claim_stable_evidence_key,
    observe_reused_claim_values,
)
from backend.modules.ontology.tabular_mapping.materialization.run_scratch_key_staging import (
    stage_key_sets,
)

if TYPE_CHECKING:
    from backend.modules.ontology.tabular_mapping.materialization.state import MaterializedRows


def record_observed_claim_ids(session: Session, result: MaterializedRows, ids: set[UUID]) -> int:
    if result.scratch is None:
        added = len(ids - result.observed_identifier_claim_ids)
        result.observed_identifier_claim_ids.update(ids)
        return added
    scratch = result.scratch
    return len(
        stage_key_sets(
            session,
            run_id=scratch.run_id,
            generation=scratch.generation,
            entries_by_kind={KIND_IDENTIFIER_CLAIM_ID: {str(value): False for value in ids}},
            allowed_kinds=frozenset({KIND_IDENTIFIER_CLAIM_ID}),
        ).get(KIND_IDENTIFIER_CLAIM_ID, set())
    )


def deduplicate_identifier_claim_values(values: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keep the last changed evidence for each logical claim in source order."""
    selected: dict[tuple[Any, ...], dict[str, Any]] = {}
    for value in values:
        key = identifier_claim_logical_key(value)
        previous = selected.get(key)
        if previous is None or identifier_claim_stable_evidence_key(
            previous
        ) != identifier_claim_stable_evidence_key(value):
            selected[key] = value
    return list(selected.values())


def prepare_materialization_identifier_claims(session: Session, result: MaterializedRows) -> None:
    """Resolve reuse candidates; other actual IDs are observed by the SQL writer."""
    reused_ids = {value["id"] for value in result.pending_reused_identifier_claim_values}
    values = result.pending_reused_identifier_claim_values + result.pending_identifier_claim_values
    retained = deduplicate_identifier_claim_values(values)
    reused = [value for value in retained if value["id"] in reused_ids]
    missing, observed = observe_reused_claim_values(session, result, reused)
    result.pending_identifier_claim_values[:] = [
        value for value in retained if value["id"] not in reused_ids
    ] + missing
    result.pending_reused_identifier_claim_values.clear()
    result.identifier_claim_count = max(
        0,
        result.identifier_claim_count
        - len(values)
        + len(result.pending_identifier_claim_values)
        + observed,
    )
