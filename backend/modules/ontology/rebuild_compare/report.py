"""Mismatches and the report that carries them.

The report never holds a stored value. A value is reduced to a keyed digest
the moment it is compared, so a caller who may not read a restricted value
cannot read it from the report, and the digests cannot be matched against a
dictionary of guesses because the key is drawn for each run and never printed.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
from collections import Counter
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

#: Field label standing in for the name of a protected property.
PROTECTED_LABEL = "<protected>"

MISSING_IN_LIVE = "missing_in_live"
MISSING_IN_REBUILD = "missing_in_rebuild"
DIFFERENT = "different"
UNEXPLAINED = "unexplained"
STALE_FOLD = "stale_fold"
DECISION_NOT_IN_FORCE = "decision_not_in_force"
CANNOT_LINK_BROKEN = "cannot_link_broken"
MEMBERSHIP_DECISION_NOT_ACCEPTED = "membership_decision_not_accepted"

#: Why an entity's base fields cannot be rebuilt from the ledger.
ORIGIN_CONTRIBUTIONS = "contributions"
ORIGIN_CREATED = "created"
ORIGIN_UNVERIFIABLE = "unverifiable"


class Digester:
    """Keyed digests of JSON values, comparable within one run only."""

    def __init__(self, key: bytes | None = None) -> None:
        self._key = key or os.urandom(32)

    def __call__(self, value: Any) -> str:
        encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)
        return hmac.new(self._key, encoded.encode(), hashlib.sha256).hexdigest()[:12]


@dataclass(frozen=True)
class Mismatch:
    entity_id: UUID | None
    field: str
    kind: str
    live: str | None = None
    rebuilt: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "entity_id": str(self.entity_id) if self.entity_id else None,
            "field": self.field,
            "kind": self.kind,
            "live_digest": self.live,
            "rebuilt_digest": self.rebuilt,
        }


@dataclass
class Report:
    project_id: UUID
    entities_scanned: int = 0
    origins: Counter = field(default_factory=Counter)
    layers_checked: Counter = field(default_factory=Counter)
    decisions_checked: int = 0
    memberships_without_decision: int = 0
    mismatches: list[Mismatch] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.mismatches

    def as_dict(self) -> dict[str, Any]:
        return {
            "project_id": str(self.project_id),
            "entities_scanned": self.entities_scanned,
            "origins": dict(self.origins),
            "layers_checked": dict(self.layers_checked),
            "decisions_checked": self.decisions_checked,
            "memberships_without_decision": self.memberships_without_decision,
            "mismatch_count": len(self.mismatches),
            "mismatches": [mismatch.as_dict() for mismatch in self.mismatches],
        }
