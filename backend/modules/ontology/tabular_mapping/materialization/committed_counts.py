"""What a failed materialization run had already committed.

The worker commits graph writes at phase checkpoints, so a run that fails
after its first row-output checkpoint leaves real entities, relationships and
provenance behind. The run row's counters used to be written only by the
success path, which left a failed run reading 0 / 0 / 0 over thousands of
committed entities.

The counts here come from the run's own resume ledger, the same source
``resume.py`` rebuilds a resumed attempt's counters from: the durable cursor
(rows and failed rows committed with the last checkpoint) and the scratch
ledger it names (entities and relationships). Both commit in the same
transaction as the outputs they describe.

A count that cannot be established is reported as unavailable. It is never
replaced by 0, because 0 reads as "nothing landed".
"""

from __future__ import annotations

import json
import logging
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import exists, select, text
from sqlmodel import Session, col

from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularMaterializationRunCursor,
)
from backend.modules.ontology.tabular_mapping.materialization.run_scratch import (
    KIND_RELATIONSHIP_KEY,
    RunScratch,
)

logger = logging.getLogger(__name__)

#: ``execution_options`` key describing how a failed run's counters were set.
COMMITTED_COUNTS_OPTION = "committed_counts"
BASIS_LEDGER = "ledger"
BASIS_UNAVAILABLE = "unavailable"


class CommittedCountsUnavailable(RuntimeError):
    """The run's ledger cannot certify what it committed."""


@dataclass(frozen=True, slots=True)
class CommittedRunCounts:
    row_count: int
    entity_count: int
    relationship_count: int
    failed_row_count: int
    failure_samples: list[dict[str, Any]]

    def run_values(self) -> dict[str, Any]:
        values: dict[str, Any] = {
            "row_count": self.row_count,
            "entity_count": self.entity_count,
            "relationship_count": self.relationship_count,
            "failed_row_count": self.failed_row_count,
        }
        if self.failure_samples:
            values["failures"] = list(self.failure_samples)
        return values


def _has_committed_outputs(session: Session, run_id: uuid.UUID) -> bool:
    return bool(
        session.execute(
            select(exists().where(col(EntityTabularContribution.materialization_run_id) == run_id))
        ).scalar()
    )


def committed_run_counts(session: Session, run_id: uuid.UUID) -> CommittedRunCounts:
    """Count what the run's ledger says it committed.

    Raises :class:`CommittedCountsUnavailable` when the ledger cannot certify
    the counts.
    """

    cursor = session.get(TabularMaterializationRunCursor, run_id)
    if cursor is None:
        # No row-output checkpoint ever committed a cursor. That is zero only
        # if the run also left no provenance behind.
        if _has_committed_outputs(session, run_id):
            raise CommittedCountsUnavailable(
                "the run committed provenance rows but has no resume cursor to count from"
            )
        return CommittedRunCounts(0, 0, 0, 0, [])
    if cursor.restart_cleanup_pending:
        raise CommittedCountsUnavailable("the run's resume ledger is awaiting restart cleanup")
    scratch = RunScratch(session, run_id=run_id, generation=cursor.scratch_generation)
    entity_count = scratch.count_entities()
    relationship_count = scratch.count_keys(KIND_RELATIONSHIP_KEY)
    if entity_count == 0 and relationship_count == 0 and _has_committed_outputs(session, run_id):
        # The scratch ledger is unlogged: a database crash empties it while the
        # cursor and the outputs survive.
        raise CommittedCountsUnavailable(
            "the run's scratch ledger is empty although its outputs were committed"
        )
    return CommittedRunCounts(
        row_count=cursor.rows_committed,
        entity_count=entity_count,
        relationship_count=relationship_count,
        failed_row_count=cursor.failure_count,
        failure_samples=list(cursor.failure_samples or []),
    )


@dataclass(frozen=True, slots=True)
class FailedRunCounts:
    """Column values and the option marker to stamp on a failed run."""

    values: dict[str, Any]
    option: dict[str, str]


def failed_run_counts(session: Session, run_id: uuid.UUID) -> FailedRunCounts:
    """Counters for a run that is being failed, or an explicit unavailable marker.

    Counting runs in a savepoint so a database error cannot poison the caller's
    transaction, which still has to record the failure itself.
    """

    try:
        with session.begin_nested():
            counts = committed_run_counts(session, run_id)
    except Exception as exc:  # noqa: BLE001 - the failure write must still happen
        logger.warning(
            "materialization run %s: could not count committed outputs: %s",
            run_id,
            exc,
            exc_info=not isinstance(exc, CommittedCountsUnavailable),
        )
        return FailedRunCounts(
            values={},
            option={"status": BASIS_UNAVAILABLE, "reason": str(exc) or type(exc).__name__},
        )
    return FailedRunCounts(values=counts.run_values(), option={"status": BASIS_LEDGER})


def merge_counts_option(option: dict[str, str]) -> Any:
    """SQL expression merging the counts marker into ``execution_options``."""

    return text(
        "coalesce(execution_options, '{}'::jsonb) || CAST(:committed_counts AS jsonb)"
    ).bindparams(committed_counts=json.dumps({COMMITTED_COUNTS_OPTION: option}))


def sweep_failure_values(session: Session, run_id: uuid.UUID) -> dict[str, Any]:
    """Terminal column values for a run the recovery sweep fails."""

    counted = failed_run_counts(session, run_id)
    return {**counted.values, "execution_options": merge_counts_option(counted.option)}


__all__ = [
    "merge_counts_option",
    "sweep_failure_values",
    "BASIS_LEDGER",
    "BASIS_UNAVAILABLE",
    "COMMITTED_COUNTS_OPTION",
    "CommittedCountsUnavailable",
    "CommittedRunCounts",
    "FailedRunCounts",
    "committed_run_counts",
    "failed_run_counts",
]
