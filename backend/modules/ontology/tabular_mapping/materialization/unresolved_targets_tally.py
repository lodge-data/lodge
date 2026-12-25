"""Relationship targets a materialization run could not resolve.

A source row that names a target the ontology does not have still
materializes; only that edge is missing. The tally keeps such a run from
reading as clean: the row loop keys each (row, relationship type, target)
reference so a replayed or resumed row counts once, and set-based passes add
a per-attempt count because they recompute from scratch every attempt.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from backend.modules.ontology.tabular_mapping.common import _json_hash, _json_safe

#: Samples kept for the run report; the count is always exact.
MAX_UNRESOLVED_TARGET_SAMPLE = 100


@dataclass
class UnresolvedTargetTally:
    #: Keys not yet flushed to the run scratch ledger.
    pending_keys: set[str] = field(default_factory=set)
    pass_count: int = 0
    samples: list[dict[str, Any]] = field(default_factory=list)

    def record(
        self,
        *,
        row_key: str,
        relationship_type: str,
        target_identity: dict[str, Any],
        foreign_reason: str | None = None,
        reason: Callable[[], str | None] | None = None,
    ) -> None:
        """Count one reference; a blank identity names no target and is skipped.

        A target of another project passes ``foreign_reason``: it is counted, and
        reported once per relationship type with that reason and no values, so the
        report never says which of that project's records exist. A target of the
        run's own project may pass ``reason`` (an identifier no live record holds,
        or that several hold), which its sample carries beside the values. It is
        a callable, evaluated only when the reference is kept as a sample.
        """

        if any(value in (None, "") for value in target_identity.values()):
            return
        identity = {str(key): _json_safe(value) for key, value in target_identity.items()}
        self.pending_keys.add(
            _json_hash({"row_key": row_key, "type": relationship_type, "target": identity})
        )
        if foreign_reason is not None:
            self.sample_without_values(relationship_type=relationship_type, reason=foreign_reason)
            return
        if len(self.samples) < MAX_UNRESOLVED_TARGET_SAMPLE:
            self.sample(
                relationship_type=relationship_type,
                target_identity=identity,
                reason=reason() if reason is not None else None,
            )

    def sample_without_values(self, *, relationship_type: str, reason: str) -> None:
        entry = {"relationship_type": relationship_type, "reason": reason}
        if entry not in self.samples and len(self.samples) < MAX_UNRESOLVED_TARGET_SAMPLE:
            self.samples.append(entry)

    def sample(
        self,
        *,
        relationship_type: str,
        target_identity: dict[str, Any],
        reason: str | None = None,
    ) -> None:
        if len(self.samples) < MAX_UNRESOLVED_TARGET_SAMPLE:
            entry: dict[str, Any] = {
                "relationship_type": relationship_type,
                "target_identity": target_identity,
            }
            if reason is not None:
                entry["reason"] = reason
            self.samples.append(entry)

    def total(self, *, flushed_row_references: int | None) -> int:
        """Row-loop references (scratch ledger, or pending keys) plus pass counts."""

        row_references = (
            flushed_row_references if flushed_row_references is not None else len(self.pending_keys)
        )
        return row_references + self.pass_count


__all__ = ["MAX_UNRESOLVED_TARGET_SAMPLE", "UnresolvedTargetTally"]
