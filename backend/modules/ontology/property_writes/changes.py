"""Record that a property's value changed over time, keeping the old value.

The one mechanism behind every change of a time-varying property that is not
a dated value sent whole: ``record_entity_property_change`` (a person or agent
saying "this changed on <date>") and a governed action writing a time-varying
property (``property_writes.action_writes``). The value being replaced is kept
in the entity's history and the new value is written dated from the change, so
the entity's value becomes the latest point of a timeline rather than a
scalar that lost its past.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_timeseries_observations import (
    EntityTimeSeriesObservation,
)
from backend.modules.ontology.timeseries.observations import (
    insert_entity_timeseries_observation,
)


@dataclass(frozen=True)
class RecordedChange:
    """The observations one change wrote: the kept old value (if any) and the new one."""

    previous: EntityTimeSeriesObservation | None
    current: EntityTimeSeriesObservation


def record_property_change(
    session: Session,
    *,
    entity: Entity,
    name: str,
    value: Any,
    value_type: str,
    changed_on: datetime,
    observed_at: datetime,
    evidence: str,
    actor_id: uuid.UUID | None,
    previous: Any = None,
    previous_since: datetime | None = None,
    source_locator: dict[str, Any] | None = None,
) -> RecordedChange:
    """Write ``value`` dated from ``changed_on``, keeping ``previous`` before it.

    ``previous`` is the value the entity held before the change, or ``None``
    when the history already holds it (or there was none). It is kept as
    holding from ``previous_since`` until ``changed_on`` when that start is
    known; otherwise as a reading taken just before the change, which the
    change itself establishes, so no start date is invented. ``observed_at``
    is when this change was recorded. The caller has authorized the write,
    forked the entity into its branch, and refreshes the latest-value shadow
    and map placement once its changes are in. Raises ``ValueError`` for a
    value the history's value type cannot hold.
    """

    kept = None
    if previous is not None:
        # Without a known start, the old value is a reading taken the day before the change.
        kept_at = observed_at if previous_since is not None else changed_on - timedelta(days=1)
        kept, _ = insert_entity_timeseries_observation(
            session,
            entity=entity,
            property_name=name,
            observed_at=kept_at,
            value=previous,
            value_type=value_type,
            evidence=(
                evidence
                if previous_since is not None
                else f"{evidence} Held until the change on {changed_on.date().isoformat()}."
            ),
            actor_id=actor_id,
            valid_from=previous_since,
            valid_to=changed_on if previous_since is not None else None,
            source_locator=source_locator,
        )
    current, _ = insert_entity_timeseries_observation(
        session,
        entity=entity,
        property_name=name,
        observed_at=observed_at,
        value=value,
        value_type=value_type,
        evidence=evidence,
        actor_id=actor_id,
        valid_from=changed_on,
        source_locator=source_locator,
    )
    return RecordedChange(previous=kept, current=current)


__all__ = ["RecordedChange", "record_property_change"]
