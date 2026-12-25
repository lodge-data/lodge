"""When a completed card stops being the card a fresh read would build.

A card changes for two reasons only. The data it reads changes, which the
project's data version records (``inputs_fence``). Or one of its time windows
turns over with nothing written: an alert nearby ends, an open-ended advisory
ages out of "active", a headline leaves the signal window. Every such window
is a comparison against ``now``, so the card records the earliest instant any
comparison it made can flip (``ChangeHorizon``) and is rebuilt then.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional

from sqlmodel import Session

from backend.modules.ontology.insights.entity_brief import ACTIVE_OPEN_ENDED_DAYS
from backend.modules.ontology.read_cache.fence import FenceExtension, read_fence


def active_until_sql(alias: str) -> str:
    """When a row of ``alias`` leaves the active set the brief's SQL reads with
    ``valid_to > now OR (valid_to IS NULL AND valid_from > now - open days)``."""

    return (
        f"COALESCE({alias}.valid_to, "
        f"{alias}.valid_from + make_interval(days => {ACTIVE_OPEN_ENDED_DAYS}))"
    )


def claimed_at_sql(alias: str) -> str:
    """The instant a signal window compares for a row of ``alias``."""

    return f"COALESCE({alias}.valid_from, {alias}.updated_at)"


def aware(value: datetime) -> datetime:
    """A stored timestamp as UTC when the column carries no zone."""

    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


@dataclass
class ChangeHorizon:
    """The earliest instant at or after ``now`` that any time comparison made
    while building one card can change its answer. ``None`` when the card holds
    until its data changes."""

    now: datetime
    at: Optional[datetime] = field(default=None)

    def note(self, *instants: Optional[datetime]) -> None:
        for instant in instants:
            if instant is None:
                continue
            instant = aware(instant)
            # At exactly ``now`` a comparison may still flip a moment later.
            if instant >= self.now and (self.at is None or instant < self.at):
                self.at = instant


#: Which relationship types are mentions shapes every card, and the version log
#: does not record type definitions, so the probe reads their digest beside it.
_MENTION_TYPES = FenceExtension(
    name="relationship_types",
    columns=(
        "(SELECT md5(coalesce(string_agg(t::text, '|' ORDER BY t.id), '')) "
        "FROM relationship_type_definitions t WHERE t.project_id = :project_id) "
        "AS relationship_types_digest"
    ),
    parameters={},
    fence=lambda row: f"types:{row.relationship_types_digest}",
)


def inputs_fence(session: Session, project_id: uuid.UUID) -> Optional[str]:
    """What every card in the project was built from, or ``None`` when nothing
    can fence it (the project is not caller-invariant, so no card is shared).

    The data version moves with every committed write to the entity and
    relationship tables a card reads. Relationship type definitions (which
    types are mentions) are not versioned, so their digest joins it.
    """

    fence = read_fence(
        session,
        project_id=project_id,
        entity_type=None,
        relationships=True,
        extensions=(_MENTION_TYPES,),
    )
    if not fence.invariant:
        return None
    return f"{fence.data_version}:{fence.extension_fence}"
