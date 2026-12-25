"""Resolve the entity ids of a traversal request through the identity resolver.

The traversal runs over the project's resolved graph, which holds surviving
entities. An id merged into another entity would be reported missing, and a
deleted id would look like one that never existed. Both are resolved first: a
merged-away id traverses from its survivor and a deleted id is reported with
its tombstone. Only what the caller may read is resolved, so an id the person
cannot read stays as it was and the engine reports it missing like any other.
"""

from __future__ import annotations

import dataclasses
import uuid
from typing import Any

from sqlmodel import Session

from backend.core.agent.network_traversal.engine import TraversalRequest
from backend.core.agent.ontology_query_refs import agent_answers


def resolve_request_ids(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    request: TraversalRequest,
) -> tuple[TraversalRequest, list[dict[str, Any]]]:
    """The request with merged-away ids replaced by survivors, and what changed.

    The second value lists each id that did not resolve to itself: ``redirect``
    entries name the survivor, ``tombstone`` entries the reason and successor.
    """

    requested = list(dict.fromkeys([*request.start_entity_ids, *request.target_entity_ids]))
    answers = {
        answer.requested_id: answer
        for answer in agent_answers(session, project_id, tenant_id, requested)
    }
    refs = [
        answer.json_wire()
        for answer in answers.values()
        if answer.status in ("redirect", "tombstone")
    ]

    def resolved(ids: tuple[uuid.UUID, ...]) -> tuple[uuid.UUID, ...]:
        out: list[uuid.UUID] = []
        for entity_id in ids:
            answer = answers[entity_id]
            target = (
                answer.entity_id if answer.status == "redirect" and answer.entity_id else entity_id
            )
            if answer.status != "tombstone" and target not in out:
                out.append(target)
        return tuple(out)

    return (
        dataclasses.replace(
            request,
            start_entity_ids=resolved(request.start_entity_ids),
            target_entity_ids=resolved(request.target_entity_ids),
        ),
        refs,
    )


__all__ = ["resolve_request_ids"]
