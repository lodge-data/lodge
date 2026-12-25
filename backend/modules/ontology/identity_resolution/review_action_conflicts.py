"""Find review-action rows that collide on an entity within one batch."""

from __future__ import annotations

import uuid
from typing import Any

from backend.models.knowledge.entity_resolution_decisions import EntityResolutionDecision


def rows_touching_retired_entities(
    rows: list[tuple[int, EntityResolutionDecision, uuid.UUID | None]],
) -> list[dict[str, Any]]:
    """Report rows that name an entity another accepted row in the batch retires.

    ``rows`` holds (line number, decision, keeper id or None for a reject).
    Accepting a merge supersedes every other open decision on the retired
    entity, so such a row would fail partway through the batch. Reporting it
    before anything is written lets the caller drop it and resubmit.
    """

    retired_by: dict[uuid.UUID, set[uuid.UUID]] = {}
    for _line_number, decision, keeper_id in rows:
        if keeper_id is None:
            continue
        for endpoint_id in (decision.source_entity_id, decision.candidate_entity_id):
            if endpoint_id is not None and endpoint_id != keeper_id:
                retired_by.setdefault(endpoint_id, set()).add(decision.id)
    conflicts: list[dict[str, Any]] = []
    for line_number, decision, _keeper_id in rows:
        for endpoint_id in (decision.source_entity_id, decision.candidate_entity_id):
            if endpoint_id is None:
                continue
            others = retired_by.get(endpoint_id, set()) - {decision.id}
            if others:
                conflicts.append(
                    {
                        "line": line_number,
                        "error": (
                            f"decision {decision.id} names entity {endpoint_id}, which "
                            f"decision {', '.join(sorted(str(o) for o in others))} in this "
                            "batch retires; accepting that merge supersedes this decision, "
                            "so leave it out of this batch"
                        ),
                    }
                )
                break
    return conflicts


__all__ = ["rows_touching_retired_entities"]
