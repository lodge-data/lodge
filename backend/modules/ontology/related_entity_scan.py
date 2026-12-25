"""Ordered pages of a relationship-filtered directory, found without enumerating it.

``related_entity_visibility`` answers "which entities have a readable edge to a
visible related entity" as one set: every edge of the cohort is canonicalized,
checked against markings, policies and scope, and only then sorted and cut to a
page. A directory of a few tens of thousands of edges pays that for every page,
even though a page is fifty rows.

An ordered page needs only the first rows of the directory in sort order. The
entities themselves are already ordered, so they are walked in that order, one
chunk at a time: each chunk is restricted to its own entities, whose edges alone
are read, and the passing rows are collected until the page is full. The
predicates are the very ones the full set applies, so a page is exactly the first
rows of the full ordered directory.
"""

from __future__ import annotations

import logging
import math
import time
import uuid
from typing import Protocol, Sequence

from backend.modules.ontology.entity_order_candidates import OwnerArms, name_walk, owner_arms
from backend.modules.ontology.entity_ordering import CursorBoundary, EntityOrder
from backend.modules.ontology.entity_visibility import EntityVisibility
from backend.modules.ontology.entity_visibility_models import EntityPageRow

#: Entities the first chunk walks, per row of the page. Each chunk costs a fixed
#: planning time however few rows it returns, so the chunk after it is sized from
#: the share of entities that passed, with a margin.
FIRST_CHUNK_PER_ROW = 5
MIN_CHUNK = 256
MAX_CHUNK = 8_192
CHUNK_MARGIN = 1.5
#: Entities walked before the walk is abandoned. A cohort this selective has
#: nothing to gain from a chunked walk; the remainder is read as one set.
SCAN_BUDGET = 32_768
#: A related cohort this small has so few edges that reading them all is faster
#: than walking the entities for the few that have one. (The cohort of 2,200
#: teams has 43,000 edges; 128 teams have about 2,400, a second's work.)
SMALL_COHORT = 128

_log = logging.getLogger(__name__)


def related_page(
    plain: EntityVisibility,
    related: EntityVisibility,
    *,
    order: EntityOrder,
    cursor_entity_id: uuid.UUID | None,
    limit: int,
    offset: int,
    compact: bool,
    projected_fields: Sequence[str],
) -> list[EntityPageRow]:
    """``related.page(...)`` for the same arguments, read chunk by chunk.

    ``plain`` is the entity visibility the relationship filter was added to and
    ``related`` the filtered one. The cursor is resolved under ``plain``: an
    entity the walk has passed need not be in the directory, only visible.
    """

    if related.related_cohort_size(SMALL_COHORT + 1) <= SMALL_COHORT:
        return related.page(
            order=order,
            cursor_entity_id=cursor_entity_id,
            limit=limit,
            offset=offset,
            projected_fields=projected_fields,
            compact=compact,
        )
    needed = offset + limit
    walker = _walker(plain, order, cursor_entity_id)
    rows: list[EntityPageRow] = []
    size = _clamp(needed * FIRST_CHUNK_PER_ROW)
    scanned = 0
    chunks = 0
    abandoned = False
    started = time.monotonic()
    while True:
        chunk_ids, exhausted = walker.next(size)
        if chunk_ids:
            rows += related.restricted_to(chunk_ids).page(
                order=order,
                limit=min(len(chunk_ids), needed - len(rows)),
                projected_fields=projected_fields,
                compact=compact,
                ordered_candidates=False,
            )
            scanned += len(chunk_ids)
            chunks += 1
        if len(rows) >= needed or exhausted:
            break
        if scanned >= SCAN_BUDGET:
            rows += related.page(
                order=order,
                cursor_boundary=walker.boundary(),
                limit=needed - len(rows),
                projected_fields=projected_fields,
                compact=compact,
            )
            abandoned = True
            break
        size = _next_size(needed - len(rows), passed=len(rows), scanned=scanned)
    _log.info(
        "related directory page: %d rows from %d entities in %d chunks, %.2fs%s",
        len(rows),
        scanned,
        chunks,
        time.monotonic() - started,
        ", walk abandoned for the full set" if abandoned else "",
    )
    return rows[offset : offset + limit]


def _clamp(size: float) -> int:
    return int(min(MAX_CHUNK, max(MIN_CHUNK, size)))


def _next_size(remaining: int, *, passed: int, scanned: int) -> int:
    """Entities to walk to find ``remaining`` more rows at the share seen so far."""

    share = max(passed, 1) / scanned
    return _clamp(math.ceil(remaining / share * CHUNK_MARGIN))


class _Walker(Protocol):
    """The entities of a visibility in page order, a chunk at a time, past a position."""

    def next(self, size: int) -> tuple[list[uuid.UUID], bool]:
        """The next ``size`` ids and whether the order is exhausted with them."""
        ...

    def boundary(self) -> CursorBoundary | None:
        """Where the walk stands, as a cursor boundary of the plain visibility."""
        ...


class _VisibleWalker:
    """Walks the visible entities with the visibility's own ordered page."""

    def __init__(self, plain: EntityVisibility, order: EntityOrder, start: CursorBoundary | None):
        self._plain = plain
        self._order = order
        self._boundary = start

    def next(self, size: int) -> tuple[list[uuid.UUID], bool]:
        chunk = self._plain.page(
            order=self._order, cursor_boundary=self._boundary, limit=size, compact=True
        )
        if chunk:
            self._boundary = CursorBoundary(
                entity_id=chunk[-1].entity_id, sort_value=chunk[-1].sort_value
            )
        return [row.entity_id for row in chunk], len(chunk) < size

    def boundary(self) -> CursorBoundary | None:
        return self._boundary


class _NameWalker:
    """Walks a type in name order straight from the name indexes.

    Nothing but project, type and archive status is checked here: the chunk's
    query applies every other guard to each id, so an id that is not visible
    simply does not pass. Taking the order from the indexes is what lets a type
    of hundreds of thousands of entities be walked in milliseconds, where the
    visibility's own page plans a sort of all of them.
    """

    def __init__(
        self,
        plain: EntityVisibility,
        order: EntityOrder,
        owners: OwnerArms,
        start: CursorBoundary | None,
    ):
        self._plain = plain
        self._order = order
        self._owners = owners
        self._past = (start.entity_id, start.sort_value) if start is not None else None

    def next(self, size: int) -> tuple[list[uuid.UUID], bool]:
        rows = name_walk(
            self._plain.session,
            self._order,
            owners=self._owners,
            params=self._plain.params,
            size=size,
            past=self._past,
        )
        if rows:
            self._past = rows[-1]
        return [entity_id for entity_id, _ in rows], len(rows) < size

    def boundary(self) -> CursorBoundary | None:
        if self._past is None:
            return None
        return CursorBoundary(entity_id=self._past[0], sort_value=self._past[1])


def _walker(
    plain: EntityVisibility, order: EntityOrder, cursor_entity_id: uuid.UUID | None
) -> _Walker:
    start = plain.cursor_boundary(order, cursor_entity_id) if cursor_entity_id is not None else None
    if order.kind == "builtin" and order.key == "name" and not plain.selective:
        owners = owner_arms(plain.session, params=plain.params)
        if owners is not None:
            return _NameWalker(plain, order, owners, start)
    return _VisibleWalker(plain, order, start)


__all__ = ["related_page"]
