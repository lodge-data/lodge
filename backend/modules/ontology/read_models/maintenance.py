"""Maintenance for the canonical relationship read model."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlmodel import Session

from backend.core.db.owner_operations import analyze_table

_DEFAULT_ANALYZE_MIN_TOTAL_CHURN = 50_000


@dataclass(frozen=True)
class RelationshipReadModelChurn:
    inserted: int = 0
    updated: int = 0
    deleted: int = 0

    @property
    def changed(self) -> bool:
        return self.inserted > 0 or self.updated > 0 or self.deleted > 0

    def as_metadata(self) -> dict[str, int]:
        return {
            "inserted": self.inserted,
            "updated": self.updated,
            "deleted": self.deleted,
        }

    @property
    def total_churn(self) -> int:
        return self.inserted + self.updated + self.deleted


def maintain_entity_relationship_read_model(
    session: Session,
    *,
    churn: RelationshipReadModelChurn,
    analyze_min_total_churn: int = _DEFAULT_ANALYZE_MIN_TOTAL_CHURN,
) -> bool:
    """Compact and refresh planner stats after relationship read-model churn."""

    if not churn.changed:
        return False
    bind = session.get_bind()
    if bind.dialect.name != "postgresql":
        analyze_table(session, "entity_relationships")
        return True
    if churn.total_churn < analyze_min_total_churn:
        return False
    # REINDEX TABLE on the shared relationships table takes exclusive locks
    # and rebuilds every index for every project; one mapping's churn must
    # not do that inline. Planner statistics are what the
    # read model needs after churn; index bloat is autovacuum's job.
    analyze_table(session, "entity_relationships")
    return True


def maintain_semantic_lift_read_model(
    session: Session,
    *,
    summary: Any,
) -> bool:
    return maintain_entity_relationship_read_model(
        session,
        churn=RelationshipReadModelChurn(
            inserted=summary.created_relationships,
            updated=summary.updated_relationships,
            deleted=summary.stale_relationship_edge_count,
        ),
    )


def maintain_tabular_read_model(
    session: Session,
    *,
    row_result: Any,
    cleanup_summary: Any,
    semantic_fact_lift_summary: Any,
    inference_summary: Any,
) -> bool:
    return maintain_entity_relationship_read_model(
        session,
        churn=RelationshipReadModelChurn(
            # The decision is only "did enough rows churn to ANALYZE"; the
            # run's in-memory relationship counter answers that without two
            # scans of the scratch key ledger to split new from updated.
            inserted=(
                row_result.relationship_count
                + semantic_fact_lift_summary.created_relationships
                + inference_summary.auto_accepted
            ),
            updated=semantic_fact_lift_summary.updated_relationships,
            deleted=(
                cleanup_summary.stale_relationship_edge_count
                + semantic_fact_lift_summary.stale_relationship_edge_count
            ),
        ),
    )


__all__ = [
    "RelationshipReadModelChurn",
    "maintain_entity_relationship_read_model",
    "maintain_semantic_lift_read_model",
    "maintain_tabular_read_model",
]
