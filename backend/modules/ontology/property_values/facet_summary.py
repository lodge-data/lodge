"""Read/refresh the Main-only, whole-project property facet cache.

``ontology_property_facet_summary`` (see that model for the storage design)
holds precomputed bounds/counts/top-values per property so a live request
never has to run the full aggregation described in
``backend.modules.ontology.property_values.facets``. This module is the only
writer and the only reader of that table.

The refresh is a keyset-paginated, resumable chunk scan, never one grouped
statement over every property and never one unbounded statement per
property: a single property can itself span millions of rows on a large
project (the query this cache replaces could run for over an hour on
one), so even "count this one property" has to be
many small bounded statements. Each chunk walks the property's own index
range (``value_number`` / ``value_date`` / ``md5(value_text)`` order) in
bounded slices, accumulating into staging columns and a keyset cursor that
persist across chunks -- and across refresh invocations, so a property that
cannot finish in one pass resumes from where it left off instead of
restarting. The published columns are only replaced once a scan reaches the
end of the property's range; a reader never observes a partial aggregate.

Eligibility for the cache:

* Main only. A caller viewing a branch must see that branch's edits, which
  this table never reflects.
* Only a caller who can read every access tuple of the project
  (``lodge_project_unrestricted_access``, the same predicate row-level
  security applies to this table). This table holds one trusted-system row
  per property counted over the whole project, which is exactly what such a
  caller sees; everyone else, and every public read (which must also honour
  ``embed``), takes the live, statement-timeout-bounded path, which counts
  only records row-level security shows them and the ``aggregate``
  operation admits.

A property with no complete cached row (never refreshed, or a recompute
still in flight) is reported ``pending`` rather than causing a full miss --
the caller (``facets.project_property_facets``) serves everything the cache
does have and takes the live path only for the pending subset. This matters
at large scale: treating one huge, still-refreshing property as reason to
discard the whole cache hit would mean the project the cache exists for
never benefits from it.

A dirty-but-complete row is still served, with its ``computed_at`` surfaced
as ``as_of`` (and ``stale`` set): a branch merge promotes rows into Main,
which can only add or fold data Main did not already count, so a
stale-but-complete row may undercount, never leak: only callers cleared
for every access tuple of the project are served it.

Per-row generation (``dirty_generation``) protects a refresh IN PROGRESS
from a dirty-mark that lands mid-accumulation. A property's chunked scan
can span many passes; every dirty-marking write (property-index
completion, a merge, the read-time fingerprint guard, the staleness
backstop, the after-commit writer hooks below) increments the row's
generation and clears its ``progress_cursor``, discarding whatever
accumulator state existed. A refresh captures the generation when it
starts accumulating a property -- inserting the row first (dirty,
incomplete) if this is the property's first-ever computation, so a write
landing during that very first accumulation has a real row to bump rather
than a no-op UPDATE against nothing -- and every subsequent write for
that accumulation, an interim ``_persist_progress`` at a chunk boundary
or the final ``_publish``, is a compare-and-set on the captured value. A
mismatch means a dirty-mark landed during this pass: the write is
skipped (not applied), and the property is left for the next pass to
recompute cleanly from the new generation's reset state. Without this,
the accumulator would mix pre- and post-write chunks, and the eventual
publish would clear ``dirty`` -- serving that stale mixed value forever,
since nothing else would ever notice. The same protection covers the
precomputed retired-member set a pass uses (see
``_resolve_retired_member_ids``): it is resolved once per pass and only
ever used by a generation-gated publish, so a merge that invalidates it
during the pass discards it the same way.

``accumulating_generation`` lets a dirty-mark skip a row that needs
nothing from it -- already dirty, and nothing currently accumulating it
-- without an unsafe guess. The capture step
(``_capture_generation_and_mark_accumulating`` for an existing row;
folded into the insert for a first-ever one) writes
``accumulating_generation = dirty_generation`` in the SAME statement that
reads the generation (``UPDATE ... RETURNING dirty_generation``), so a
concurrent dirty-mark cannot land in the gap between reading and
recording "this generation is being worked on." Every write that ends a
pass's involvement with a property -- ``_publish`` on success, or the
final ``_persist_progress`` when a pass yields without finishing --
clears it back to ``NULL``; an interim ``_persist_progress`` between
chunks of the SAME pass leaves it set.

A yielding pass's final write clears ``accumulating_generation`` but
deliberately keeps ``progress_cursor`` (and the staging accumulator) set,
so the next dispatched pass resumes instead of restarting -- meaning
BETWEEN passes of a multi-pass property, the row is dirty, nothing is
accumulating it, and yet it is NOT idle: it holds a paused accumulation a
landing write must still invalidate. A skip condition that only checked
``accumulating_generation`` would miss exactly this window (measured:
a property large enough to span multiple passes -- what the
biggest properties need -- sits in this window for the whole gap between
dispatches), letting a write land unmarked, the next pass resume from
the stale cursor into the SAME captured generation, and its CAS publish
succeed with pre- and post-write chunks mixed into one published value.
So a dirty-mark's own WHERE is ``NOT dirty OR accumulating_generation IS
NOT NULL OR progress_cursor IS NOT NULL``: a row is skip-eligible only
when it is dirty, not (recently) accumulating, AND has no saved partial
progress -- three conditions, not two. A row failing any of them is
always bumped: mid-accumulation right now, left mid-accumulation by a
crashed process, or merely paused between passes are all
indistinguishable from this table alone and all equally unsafe to skip.
The dirty-mark's own write always clears both ``accumulating_generation``
and ``progress_cursor`` to ``NULL``: whatever generation was being or had
been accumulated is now stale regardless, so there is nothing left to
protect by leaving either set (and clearing ``progress_cursor`` is what
makes the NEXT pass restart clean rather than resume into a
generation-mismatched accumulator that would just be discarded anyway).
Sustained bulk writes into an already-dirty, never-started property then
take no lock on its row at all; a refresh -- including a paused,
between-passes one -- is invalidated by any write that lands while it is
genuinely still its responsibility to finish.

This is also why ``mark_project_facet_summary_dirty`` (whole-project,
used by a merge, the batch resync paths, and nothing else) never filters
on ``complete``: an INCOMPLETE row can hold exactly this kind of paused,
between-passes accumulation, and a merge landing in that window must
invalidate it the same way it would a complete row's stale-with-as_of
recompute. ``_NEEDS_MARK`` -- not a ``complete`` filter -- is what
decides whether any given row needs the write.

Writers of ``OntologyPropertyValue`` on Main:

* Property-index completion and a branch merge mark the affected rows
  dirty directly, synchronously (``tabular_property_index.py`` /
  ``project_branches.py``) -- these are already background/worker paths,
  not a hot request-serving transaction, so marking inline costs nothing
  a caller waits on.
* ``property_values.service.sync_entity_property_values`` /
  ``sync_relationship_property_values`` -- the single-target write path
  most other Main writers (entity profile edits, ownership changes, geo
  binding resync, the ``property_writeback`` pipeline node, identity
  -resolution run resets, registry entity/relationship creation, single
  -pass extraction, operation effects on relationships) go through -- and
  the set-based batch resync paths (``sync_property_values_for_entity_
  ids`` / ``..._for_new_entity_ids`` / ``..._for_relationship_ids``,
  scoped to the whole project rather than to specific names by default:
  they do not track which property names a batch touched without a much
  larger change to their set-based/COPY internals -- used by entity
  -merge, reclassification, and the timeseries native-shadow sync; their
  ``mark_dirty=False`` opt-out is used by materialization's own calls,
  since the property-index completion hook already marks just that
  mapping's own properties, more precisely) all run inside the calling
  writer's OWN transaction on hot paths. Marking the shared per
  -(project, property) summary rows there would hold their row locks
  until the writer commits -- serializing concurrent writers on one
  project, and risking deadlock between two writers that touch
  overlapping property sets in different orders. These instead SCHEDULE
  the mark (``facet_summary_dirty_after_commit.
  schedule_facet_summary_dirty_mark``) for a global ``after_commit``
  listener to apply in its own short transaction once the writer's data
  is durably committed -- the row lock this takes is held only as long as
  that one UPDATE, never for the length of the writer's transaction, and
  is skipped entirely for a row that is already dirty and idle (see
  ``accumulating_generation`` above), so sustained bulk writes into an
  already-dirty property cost nothing here after the first mark.
* The staleness backstop (``mark_stale_rows_dirty``, run by the sweep)
  marks any complete, non-dirty row older than ``STALE_AFTER`` dirty
  regardless of cause, bounding every writer's worst-case staleness --
  including a scheduled mark lost to a process crash between the writer's
  commit and the after-commit listener running, and any writer this list
  missed.
"""

from __future__ import annotations

import json
import logging
import time
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import OperationalError
from sqlmodel import Session, col, select

from backend.models.base import utcnow
from backend.models.knowledge.ontology_property_facet_summary import (
    FACET_ALGORITHM_VERSION,
    POLICY_SCOPE_SENSITIVE,
    OntologyPropertyFacetSummary,
)
from backend.modules.ontology.property_values.facet_cache_eligibility import (
    cache_eligible as cache_eligible,
)
from backend.modules.ontology.property_values.facet_chunk_sizing import initial_chunk_rows

logger = logging.getLogger(__name__)

#: Stored top-values cap. Generous relative to any UI's requested
#: ``top_values_limit`` (routes cap that at 100) so a cache hit never needs
#: to fall back to live just to satisfy a wider request.
STORED_TOP_VALUES_CAP = 100

#: Rows fetched per chunk statement. Bounded so a chunk's cost -- an index
#: range scan plus one entity probe per distinct entity -- stays small and
#: predictable regardless of the property's total size. The entity probes
#: dominate with a cold cache (about one block each), so a chunk is sized to fit
#: ``PER_CHUNK_STATEMENT_TIMEOUT_MS`` cold.
CHUNK_ROWS = 5_000

#: Smallest chunk a timed-out chunk shrinks to before the property yields
#: for the pass. Text chunks read a heap row per value, so a cold cache can
#: push even a ``CHUNK_ROWS`` chunk past its deadline; a quarter of it, read
#: from the same cursor, is warmer and smaller.
MIN_CHUNK_ROWS = 500

#: Index rows per block of the ordered covering indexes (``id`` plus the
#: included columns, about 110 bytes a row), for the pacer's I/O estimate.
_COVERED_ROWS_PER_BLOCK = 60

#: Per-statement bound for one chunk (the candidate-fetch UNION ALL or the
#: chunk-scoped visibility check). Background, but still bounded per
#: statement: a runaway plan on one chunk must cost that chunk (persisted
#: progress, retried next pass), never the whole refresh.
PER_CHUNK_STATEMENT_TIMEOUT_MS = 5_000

#: Wall-clock budget for one property within one refresh() call. A property
#: that cannot finish in this budget persists its progress and yields to the
#: next property in the same pass; the sweep's next dispatch resumes it.
MAX_SECONDS_PER_PROPERTY_PER_PASS = 30.0

#: Working-set cap for the text accumulator's distinct-value counts while a
#: chunk scan is in flight. Bounded so a high-cardinality property cannot
#: grow the staged JSON without limit; the smallest-count entries are
#: evicted first. Generous relative to any realistic facet's top-N (capped
#: at 100 when published) -- a pathological distribution with thousands of
#: near-tied distinct values could in principle evict a value that would
#: later have been top-N; documented, not solved, the same class of
#: accepted approximation as ``compaction_pacing``'s I/O estimate.
TEXT_WORKING_SET_CAP = 5_000

#: Session advisory-lock namespace for "one refresh per project at a time"
#: (same pattern as backend.modules.project_branches.readiness_refresh).
_ADVISORY_LOCK_NAMESPACE = 0x66616373  # "facs"

_FILTER_FORMAT = "key:op:value with op in eq|neq|contains|in|gt|gte|lt|lte|between|exists"

#: The one stored scope: the complete Main population, counted by the trusted
#: system and served only to callers cleared for every access tuple.
_SUMMARY_SCOPE = POLICY_SCOPE_SENSITIVE


def _resolve_retired_member_ids(session: Session, project_id: uuid.UUID) -> frozenset[uuid.UUID]:
    """Merge-retired member entity ids for ``project_id``'s active revision.

    Resolve once per pass and test each bounded candidate page against the
    resulting set. This avoids repeating the recursive walk and avoids sending
    the full set to PostgreSQL for every chunk. An empty result means no
    exclusion is needed.
    """

    from backend.modules.ontology.active_revision_access import (
        active_entity_graph_revision_id,
    )
    from backend.modules.ontology.identity_resolution.revisions.revision_sql import (
        effective_revision_membership_cte,
    )

    active_revision_id = active_entity_graph_revision_id(session, project_id=project_id)
    if active_revision_id is None:
        return frozenset()
    rows = session.execute(
        sa.text(
            f"""
            WITH RECURSIVE {effective_revision_membership_cte()}
            SELECT member_entity_id FROM effective_revision_memberships
            """
        ).bindparams(sa.bindparam("active_revision_id", value=active_revision_id))
    ).all()
    return frozenset(row[0] for row in rows)


#: Every dirty-marking write applies exactly these values: set dirty,
#: bump the generation (so an in-flight refresh's compare-and-set fails
#: and discards its accumulation -- see the module docstring), clear the
#: keyset cursor (the staged accumulator it pointed at is no longer
#: trustworthy; a reset cursor makes the next pass start clean instead of
#: resuming into a generation-mismatched accumulator that will only ever
#: be discarded anyway), and clear ``accumulating_generation`` (whatever
#: generation was being accumulated is now stale regardless, so there is
#: nothing left for a later mark to protect by leaving it set).
def _dirty_values() -> dict[str, Any]:
    return {
        "dirty": True,
        "dirty_generation": col(OntologyPropertyFacetSummary.dirty_generation) + 1,
        "progress_cursor": None,
        "accumulating_generation": None,
    }


#: A row that is dirty AND idle (no capture step has recorded that a pass
#: is accumulating it since the last thing that cleared
#: ``accumulating_generation``) AND has no saved progress from a prior
#: pass (``progress_cursor IS NULL``) needs nothing from another
#: dirty-mark: it is already flagged for recompute, and there is no
#: in-flight OR paused accumulation to invalidate. Skipping it here means
#: the UPDATE's WHERE excludes the row entirely -- no row lock taken, not
#: just a no-op write -- so sustained bulk writes into an already-dirty,
#: idle, never-started property cost nothing after the first mark.
#:
#: ``progress_cursor IS NOT NULL`` must ALSO force a bump, not just
#: ``accumulating_generation``: a multi-pass property that yielded without
#: finishing clears ``accumulating_generation`` back to NULL at the end of
#: each pass (nothing is accumulating it BETWEEN dispatched refreshes) but
#: leaves ``progress_cursor``/the staging accumulator set so the next pass
#: resumes instead of restarting. A write landing in that between-passes
#: window is real data the resumed accumulation must not silently miss --
#: skipping the mark there would leave dirty_generation unchanged, the
#: next pass would resume from the stale cursor, capture the SAME
#: generation, and its CAS publish would succeed with pre- and post-write
#: chunks mixed in one published value. So: a row is skip-eligible only
#: when it is dirty, not currently/recently accumulating, AND has never
#: made partial progress worth protecting -- any saved cursor makes it
#: unsafe to skip, exactly like an in-flight accumulation.
#:
#: A row with ``accumulating_generation IS NOT NULL`` is always bumped
#: regardless: it is either genuinely being accumulated right now, or was
#: left that way by a process that crashed mid-pass, and the two are
#: indistinguishable from this table alone -- exactly the ambiguity
#: ``accumulating_generation`` exists to remove is which one of THOSE two
#: cases this is, not whether to bump; a stale leftover capture is just as
#: unsafe to skip as a live one; see the module docstring.
_NEEDS_MARK = sa.or_(
    sa.not_(col(OntologyPropertyFacetSummary.dirty)),
    col(OntologyPropertyFacetSummary.accumulating_generation).is_not(None),
    col(OntologyPropertyFacetSummary.progress_cursor).is_not(None),
)


def mark_project_facet_summary_dirty(session: Session, project_id: uuid.UUID) -> int:
    """Mark every cached row for ``project_id`` dirty (skip-eligible ones
    excepted -- see ``_NEEDS_MARK``); returns the row count.

    Called after a write that may have invalidated the cache project-wide
    (a merge). The caller commits. This covers INCOMPLETE rows too, not
    just complete ones: an incomplete row can hold a paused, multi-pass
    accumulation (``progress_cursor`` set) that a merge landing between
    passes must invalidate the same way it would a complete row's
    recompute -- ``_NEEDS_MARK`` is what actually decides whether a given
    row needs the write, not a ``complete`` filter here. The sweep or the
    next dispatched refresh recomputes dirty rows.
    """

    from typing import cast

    from sqlalchemy.engine import CursorResult

    result = cast(
        "CursorResult[Any]",
        session.execute(
            sa.update(OntologyPropertyFacetSummary)
            .where(col(OntologyPropertyFacetSummary.project_id) == project_id, _NEEDS_MARK)
            .values(**_dirty_values())
        ),
    )
    return int(result.rowcount or 0)


def mark_project_properties_facet_summary_dirty(
    session: Session, project_id: uuid.UUID, property_names: list[str]
) -> int:
    """Mark only ``property_names``' cached rows dirty.

    Narrower than ``mark_project_facet_summary_dirty``: a Main
    property-index run for one tabular mapping only writes that mapping's
    own properties, so marking every property in the project dirty on
    every property-index run forces a full-project rescan for properties
    nothing touched -- on a wide project, hundreds of properties re-walked
    on every mapping's routine reindex. The caller commits. A no-op for an
    empty ``property_names`` list (returns 0 without a round trip). A
    branch merge still marks the whole project dirty via
    ``mark_project_facet_summary_dirty``: a merge can promote or fold
    arbitrary properties, not just one mapping's.
    """

    if not property_names:
        return 0
    from typing import cast

    from sqlalchemy.engine import CursorResult

    result = cast(
        "CursorResult[Any]",
        session.execute(
            sa.update(OntologyPropertyFacetSummary)
            .where(
                col(OntologyPropertyFacetSummary.project_id) == project_id,
                col(OntologyPropertyFacetSummary.property_name).in_(property_names),
                _NEEDS_MARK,
            )
            .values(**_dirty_values())
        ),
    )
    return int(result.rowcount or 0)


#: Staleness backstop for Main property-value writers that do not
#: individually dirty-mark the cache (see the module docstring's writer
#: list). 24h: generous enough that a healthy project's sweep cost stays
#: near zero (most writes DO hook the cache directly and never reach this
#: age), tight enough to give every writer -- hooked or not -- a bounded
#: worst-case staleness that matches the existing "stale-with-as_of" UX
#: contract already established for dirty rows: this just turns "stale
#: until something else notices" into "stale for at most a day."
STALE_AFTER = timedelta(hours=24)


def mark_stale_rows_dirty(session: Session, *, older_than: timedelta = STALE_AFTER) -> int:
    """Mark complete, non-dirty rows older than ``older_than`` dirty; returns the count.

    Called by the sweep (``property_facet_summary_sweep.py``), not by any
    write path. The caller commits. A row this marks stays servable
    (stale-with-``as_of``) until the sweep's dispatched refresh recomputes
    it -- the same as any other dirty row.
    """

    from typing import cast

    from sqlalchemy.engine import CursorResult

    cutoff = utcnow() - older_than
    result = cast(
        "CursorResult[Any]",
        session.execute(
            sa.update(OntologyPropertyFacetSummary)
            .where(
                col(OntologyPropertyFacetSummary.complete).is_(True),
                col(OntologyPropertyFacetSummary.dirty).is_(False),
                col(OntologyPropertyFacetSummary.computed_at) < cutoff,
            )
            .values(**_dirty_values())
        ),
    )
    return int(result.rowcount or 0)


def read_cached_facets(
    session: Session,
    project_id: uuid.UUID,
    *,
    selected: list[Any],
    top_values_limit: int,
) -> dict[str, Any]:
    """Cached ``filterable_properties`` for every definition in ``selected``.

    Always returns a full envelope covering every requested property: one
    never refreshed (or whose recompute is still in flight) comes back with
    ``"pending": true`` instead of causing the whole read to miss. The
    caller (``facets.project_property_facets``) takes the live path only
    for the pending subset.
    """

    if not selected:
        return _empty_envelope()
    selected_names = [definition.name for definition in selected]
    value_type_by_name = {definition.name: definition.value_type for definition in selected}
    rows = session.exec(
        select(OntologyPropertyFacetSummary).where(
            col(OntologyPropertyFacetSummary.project_id) == project_id,
            col(OntologyPropertyFacetSummary.policy_scope) == _SUMMARY_SCOPE,
            col(OntologyPropertyFacetSummary.property_name).in_(selected_names),
            col(OntologyPropertyFacetSummary.complete).is_(True),
            col(OntologyPropertyFacetSummary.algorithm_version) == FACET_ALGORITHM_VERSION,
        )
    ).all()
    by_name = {row.property_name: row for row in rows}

    keys: list[dict[str, Any]] = []
    as_of: datetime | None = None
    stale = False
    for name in selected_names:
        row = by_name.get(name)
        if row is None:
            keys.append({"key": name, "value_type": value_type_by_name[name], "pending": True})
            continue
        stale = stale or row.dirty
        as_of = row.computed_at if as_of is None or row.computed_at < as_of else as_of
        if row.count == 0:
            continue
        entry: dict[str, Any] = {
            "key": row.property_name,
            "value_type": row.value_type,
            "count": int(row.count),
        }
        if row.value_type == "number":
            entry["min"] = float(row.min_number) if row.min_number is not None else None
            entry["max"] = float(row.max_number) if row.max_number is not None else None
        elif row.value_type == "date":
            entry["min"] = str(row.min_date) if row.min_date is not None else None
            entry["max"] = str(row.max_date) if row.max_date is not None else None
        else:
            top_values = row.top_values or []
            entry["top_values"] = top_values[: max(1, min(top_values_limit, 100))]
        keys.append(entry)
    return {
        "filterable_properties": keys,
        "filter_format": _FILTER_FORMAT,
        "source": "cache",
        "partial": any(entry.get("pending") for entry in keys),
        "stale": stale,
        "as_of": as_of.isoformat() if as_of is not None else None,
    }


def _empty_envelope() -> dict[str, Any]:
    return {
        "filterable_properties": [],
        "filter_format": _FILTER_FORMAT,
        "source": "cache",
        "partial": False,
        "stale": False,
        "as_of": None,
    }


# ---------------------------------------------------------------------------
# Refresh: a keyset-paginated, resumable chunk scan per (property, scope).
# ---------------------------------------------------------------------------


@dataclass
class RefreshReport:
    #: True when another refresh already held the project's lock; this call
    #: did nothing.
    skipped_locked: bool = False
    #: Properties whose scan reached the end of their range and published.
    refreshed: int = 0
    #: Properties that made progress but did not finish this pass (a chunk
    #: timed out, or the per-property wall-clock budget ran out); progress
    #: is persisted and they stay dirty for the next dispatch.
    in_progress: int = 0
    in_progress_properties: list[str] = field(default_factory=list)


@dataclass
class _Accumulator:
    count: int = 0
    min_number: Any = None
    max_number: Any = None
    min_date: Any = None
    max_date: Any = None
    #: Text only: value -> running count, evicted at TEXT_WORKING_SET_CAP.
    value_counts: dict[str, int] = field(default_factory=dict)


def _lock_key(project_id: uuid.UUID) -> int:
    return (_ADVISORY_LOCK_NAMESPACE << 32) | (project_id.int & 0xFFFFFFFF)


def _try_lock_project(session: Session, project_id: uuid.UUID) -> bool:
    return bool(
        session.execute(
            sa.text("SELECT pg_try_advisory_lock(:key)"), {"key": _lock_key(project_id)}
        ).scalar_one()
    )


def _unlock_project(session: Session, project_id: uuid.UUID) -> None:
    session.execute(sa.text("SELECT pg_advisory_unlock(:key)"), {"key": _lock_key(project_id)})


def refresh_project_facet_summary(
    session: Session,
    project_id: uuid.UUID,
    *,
    pacer: Any = None,
    top_values_limit: int = STORED_TOP_VALUES_CAP,
    max_seconds_per_property: float = MAX_SECONDS_PER_PROPERTY_PER_PASS,
    max_chunks_per_property: int | None = None,
    clock: Any = time.monotonic,
) -> RefreshReport:
    """Recompute every dirty or incomplete cached row for ``project_id``, pinned to Main.

    At most one refresh runs per project at a time (a session advisory
    lock): a second call while one is in flight returns immediately with
    ``skipped_locked=True``. A property that cannot finish within
    ``max_seconds_per_property`` (or, if set, after ``max_chunks_per_property``
    chunks -- a deterministic knob tests use instead of racing the clock)
    persists its keyset cursor and staging accumulator and is left dirty;
    the next dispatched refresh resumes it exactly where it stopped rather
    than restarting the scan.
    """

    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.modules.ontology.property_values.facets import (
        _property_value_scope,
        _selected_property_definitions,
    )

    with selected_branch_scope(None):
        if not _try_lock_project(session, project_id):
            session.rollback()
            return RefreshReport(skipped_locked=True)
        try:
            selected = _selected_property_definitions(session, project_id)
            active_pacer = pacer if pacer is not None else _default_pacer()
            report = RefreshReport()
            # Resolve once and filter each bounded candidate page in memory.
            # Sending the entire set to PostgreSQL for every chunk can dwarf
            # the page itself on projects with many retired records.
            retired_member_ids = _resolve_retired_member_ids(session, project_id)
            policy_scope = _SUMMARY_SCOPE
            # The trusted system counts the whole Main population: no
            # operation gate, served only to callers cleared for every tuple.
            scope, tenant_id = _property_value_scope(
                session,
                project_id,
                operation=None,
                precomputed_retired_member_ids=frozenset(),
            )
            existing = {
                row.property_name: row
                for row in session.exec(
                    select(OntologyPropertyFacetSummary).where(
                        col(OntologyPropertyFacetSummary.project_id) == project_id,
                        col(OntologyPropertyFacetSummary.policy_scope) == policy_scope,
                    )
                ).all()
            }
            for definition in selected:
                row = existing.get(definition.name)
                if (
                    row is not None
                    and row.complete
                    and not row.dirty
                    and row.algorithm_version == FACET_ALGORITHM_VERSION
                ):
                    continue  # already fresh -- this is what makes a resume cheap
                _refresh_one_property(
                    session,
                    project_id=project_id,
                    tenant_id=tenant_id,
                    policy_scope=policy_scope,
                    definition=definition,
                    scope=scope,
                    existing_row=row,
                    top_values_limit=top_values_limit,
                    pacer=active_pacer,
                    max_seconds=max_seconds_per_property,
                    max_chunks=max_chunks_per_property,
                    clock=clock,
                    report=report,
                    retired_member_ids=retired_member_ids,
                )
            return report
        finally:
            session.rollback()
            _unlock_project(session, project_id)
            session.commit()


def _insert_placeholder_row(
    session: Session, project_id: uuid.UUID, policy_scope: str, definition: Any
) -> OntologyPropertyFacetSummary:
    """Insert a dirty, incomplete, ACCUMULATING row for a property with none yet.

    ``accumulating_generation=0`` alongside ``dirty_generation``'s default
    0: this insert IS the capture step for a first-ever accumulation (see
    ``_capture_generation_and_mark_accumulating`` for the existing-row
    case), so a dirty-mark landing right after this insert sees a row
    that is dirty AND accumulating, and bumps it -- see ``_NEEDS_MARK``.

    ``ON CONFLICT DO NOTHING``, then re-select either way: the per-project
    advisory lock means no other refresh can race this insert, but a
    defensive re-select costs nothing and means this never trusts an
    assumption about the row's generation over what is actually there.
    """

    stmt = (
        pg_insert(OntologyPropertyFacetSummary)
        .values(
            project_id=project_id,
            property_name=definition.name,
            value_type=definition.value_type,
            policy_scope=policy_scope,
            count=0,
            dirty=True,
            complete=False,
            accumulating_generation=0,
        )
        .on_conflict_do_nothing(index_elements=["project_id", "policy_scope", "property_name"])
    )
    session.execute(stmt)
    return session.exec(
        select(OntologyPropertyFacetSummary).where(
            col(OntologyPropertyFacetSummary.project_id) == project_id,
            col(OntologyPropertyFacetSummary.policy_scope) == policy_scope,
            col(OntologyPropertyFacetSummary.property_name) == definition.name,
        )
    ).one()


def _capture_generation_and_mark_accumulating(
    session: Session, project_id: uuid.UUID, policy_scope: str, definition: Any
) -> int:
    """Atomically record that this pass is accumulating the row's CURRENT
    generation, and return that generation.

    Written in the SAME statement that reads it (``UPDATE ... SET
    accumulating_generation = dirty_generation RETURNING dirty_generation``)
    so a concurrent dirty-mark cannot land in the gap between reading the
    generation and recording that it is now being accumulated: either the
    mark lands first (this captures the already-bumped value, correct),
    or this lands first (the mark then sees ``accumulating_generation IS
    NOT NULL`` and bumps anyway -- see ``_NEEDS_MARK``).
    """

    result = session.execute(
        sa.update(OntologyPropertyFacetSummary)
        .where(
            col(OntologyPropertyFacetSummary.project_id) == project_id,
            col(OntologyPropertyFacetSummary.policy_scope) == policy_scope,
            col(OntologyPropertyFacetSummary.property_name) == definition.name,
        )
        .values(accumulating_generation=col(OntologyPropertyFacetSummary.dirty_generation))
        .returning(col(OntologyPropertyFacetSummary.dirty_generation))
    )
    return int(result.scalar_one())


def _refresh_one_property(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    policy_scope: str,
    definition: Any,
    scope: Any,
    existing_row: OntologyPropertyFacetSummary | None,
    top_values_limit: int,
    pacer: Any,
    max_seconds: float,
    max_chunks: int | None,
    clock: Any,
    report: RefreshReport,
    retired_member_ids: frozenset[uuid.UUID],
) -> None:
    from backend.modules.project_branches.main_references import (
        bounded_statement,
        is_statement_timeout,
    )

    name = definition.name
    value_type = definition.value_type
    chunk_rows = initial_chunk_rows(existing_row, CHUNK_ROWS)
    chunk_floor = min(MIN_CHUNK_ROWS, chunk_rows)
    chunk_ceiling = CHUNK_ROWS
    if existing_row is None:
        # A dirty-mark is an UPDATE: it is a no-op against a property with
        # no row yet, so a write landing during this property's FIRST-EVER
        # accumulation would otherwise have nothing to bump, and the
        # eventual publish -- captured_generation=0 racing against a row
        # that still does not exist -- would insert the pre-write result
        # as clean. Insert the row now, before accumulating anything --
        # already accumulating (see _insert_placeholder_row) -- so every
        # later dirty-mark this pass overlaps has a real row to bump; the
        # publish stays an ordinary compare-and-set on it.
        existing_row = _insert_placeholder_row(session, project_id, policy_scope, definition)
        session.commit()
        captured_generation = existing_row.dirty_generation
    else:
        # Existing row: the capture IS the "start accumulating" write --
        # see _capture_generation_and_mark_accumulating's docstring for
        # why reading and recording must be the same statement.
        captured_generation = _capture_generation_and_mark_accumulating(
            session, project_id, policy_scope, definition
        )
        session.commit()
    # Every write below is a compare-and-set on captured_generation: a
    # dirty-mark landing mid-pass (property-index completion, a merge, the
    # fingerprint guard, the staleness backstop) bumps the row's live
    # generation, so the next compare-and-set here fails, and we discard
    # rather than publish a value that mixes pre- and post-write chunks --
    # see the module docstring.
    acc, cursor = _resume_accumulator(existing_row, value_type)
    started = clock()
    finished = False
    generation_lost = False
    chunks_done = 0
    while True:
        if clock() - started >= max_seconds:
            break
        if max_chunks is not None and chunks_done >= max_chunks:
            break
        try:
            with bounded_statement(session, PER_CHUNK_STATEMENT_TIMEOUT_MS):
                kept, next_cursor, exhausted, ios = _run_chunk(
                    session,
                    scope,
                    project_id,
                    tenant_id,
                    name,
                    value_type,
                    cursor,
                    chunk_rows,
                    retired_member_ids=retired_member_ids,
                )
        except OperationalError as exc:
            if not is_statement_timeout(exc):
                raise
            # The attempt still read from disk until it was cancelled, so it
            # pays the pacer like a finished chunk would.
            _pace_outside_transaction(
                session, pacer, _chunk_ios(value_type, chunk_rows, chunk_rows)
            )
            if chunk_rows > chunk_floor:
                # Keep the reduced ceiling for this pass so every successful
                # chunk does not immediately retry the size that timed out.
                chunk_ceiling = max(chunk_floor, chunk_rows // 4)
                chunk_rows = chunk_ceiling
                continue
            # Even the smallest chunk timed out; persist what is already
            # accumulated and retry the same cursor next pass.
            break
        _accumulate(acc, value_type, kept)
        cursor = next_cursor
        chunks_done += 1
        # Probe upward until this pass encounters its first slow size.
        chunk_rows = min(chunk_ceiling, chunk_rows * 4)
        _pace_outside_transaction(session, pacer, ios)
        if exhausted:
            finished = True
            break
        if not _persist_progress(
            session, project_id, policy_scope, definition, acc, cursor, captured_generation
        ):
            session.rollback()
            generation_lost = True
            break
        session.commit()

    if generation_lost:
        report.in_progress += 1
        report.in_progress_properties.append(f"{policy_scope}:{name} (generation changed)")
        return

    if finished:
        published = _publish(
            session,
            project_id=project_id,
            policy_scope=policy_scope,
            definition=definition,
            acc=acc,
            top_values_limit=top_values_limit,
            captured_generation=captured_generation,
        )
        if published:
            session.commit()
            report.refreshed += 1
        else:
            session.rollback()
            report.in_progress += 1
            report.in_progress_properties.append(f"{policy_scope}:{name} (generation changed)")
    else:
        if _persist_progress(
            session,
            project_id,
            policy_scope,
            definition,
            acc,
            cursor,
            captured_generation,
            dirty=True,
            still_accumulating=False,
        ):
            session.commit()
            report.in_progress += 1
            report.in_progress_properties.append(f"{policy_scope}:{name}")
        else:
            session.rollback()
            report.in_progress += 1
            report.in_progress_properties.append(f"{policy_scope}:{name} (generation changed)")


def _resume_accumulator(
    row: OntologyPropertyFacetSummary | None, value_type: str
) -> tuple[_Accumulator, tuple[Any, uuid.UUID] | None]:
    if row is None or row.progress_cursor is None:
        return _Accumulator(), None
    # Older scans could count retired records and numeric cursors lost
    # precision. Discard their partial counts before publishing an exact scan.
    if json.loads(row.progress_cursor).get("v") != 2:
        return _Accumulator(), None
    acc = _Accumulator(
        count=row.staging_count or 0,
        min_number=row.staging_min_number,
        max_number=row.staging_max_number,
        min_date=row.staging_min_date,
        max_date=row.staging_max_date,
        value_counts={entry["value"]: entry["count"] for entry in (row.staging_top_values or [])},
    )
    cursor = _parse_cursor(row.progress_cursor, value_type)
    return acc, cursor


def _parse_cursor(text_value: str, value_type: str) -> tuple[Any, uuid.UUID]:
    """Inverse of ``_cursor_to_text``: a ``(key, id)`` total-order position."""

    data = json.loads(text_value)
    return _key_from_json(data["key"], value_type), uuid.UUID(data["id"])


def _cursor_to_text(cursor: tuple[Any, uuid.UUID], value_type: str) -> str:
    """Persist the ``(key, id)`` keyset position as JSON (id is always a UUID).

    ``id`` -- the row's own primary key, not ``entity_id`` -- is the
    tie-breaker: a branch overlay can leave two rows with the same
    entity_id and even the same value for one property (a Main row and a
    not-currently-visible branch row), and only the primary key is
    guaranteed unique. Without a tie-breaker at all, ``key`` alone is not
    a total order, and a chunk boundary landing inside a run of tied keys
    has no well-defined resume point.
    """

    key, row_id = cursor
    return json.dumps({"v": 2, "key": _key_to_json(key, value_type), "id": str(row_id)})


def _key_to_json(key: Any, value_type: str) -> Any:
    if value_type == "number":
        return str(key)  # exact, no float round-trip
    if value_type == "date":
        return key.isoformat()
    return key  # text: already the md5 hex digest


def _key_from_json(raw: Any, value_type: str) -> Any:
    if value_type == "number":
        return Decimal(raw)
    if value_type == "date":
        return date.fromisoformat(raw)
    return raw


def _run_chunk(
    session: Session,
    scope: Any,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    name: str,
    value_type: str,
    cursor: tuple[Any, uuid.UUID] | None,
    chunk_rows: int,
    *,
    retired_member_ids: frozenset[uuid.UUID] = frozenset(),
) -> tuple[list[Any], tuple[Any, uuid.UUID] | None, bool, float]:
    """One chunk of at most ``chunk_rows``. Returns ``(kept_values, next_cursor, exhausted, ios)``.

    Two steps, not one, because a property that covers most of a large
    project's entities defeats the planner's join ordering: asked for
    ``ORDER BY value_number LIMIT n`` pre-joined to ``entities`` in one
    statement, Postgres chose a full sequential scan of entities over using
    the property's own index once that property was no longer a small
    minority of the table, which can outlast the per-chunk timeout on every
    attempt so the refresh never converges.

    Step one fetches the ordered, bounded, cursor-seeked keyset with every
    condition that reads only the value row itself already applied -- project,
    tenant and branch bounds (``scope.value_row_clauses``). Retired members
    are filtered from the bounded page before the entity probe; the cursor
    still advances over every candidate, including a fully retired page.
    For numbers and dates the ordered index
    carries every column those conditions and the select list read (migration
    0751), so this step is an index-only range scan. Step two asks which of
    the chunk's entities are live members of the project
    (``scope.visible_entity_ids``), an index-only probe bounded by the chunk
    size. Neither step re-reads value rows: the earlier design re-fetched each
    candidate by ``entity_id`` to apply the scope join, a random heap read per
    row that dominated the chunk, on top of a step one that read every
    candidate's heap row for the same reason.

    Step one is split into one arm per distinct ``tenant_id`` value a row here
    can carry (``IS NULL`` and, when the project has one, ``= :tenant``), each
    independently limited to the chunk size and UNION ALL'd.
    ``tenant_id IS NULL OR tenant_id = :tenant`` is two disjoint sub-ranges
    of the index (project_id, tenant_id, property_name, key): no single
    ordered index scan answers it, so the planner falls back to
    enumerating everything matching and sorting -- the same O(n)-per-chunk
    failure the two-step split alone does not fix. Each arm written
    separately lets Postgres plan it as a Merge Append (or a Limit over
    ordered Index (Only) Scans), which can stop after one chunk.

    Each arm's ``ORDER BY`` spells out the index's full column prefix --
    ``project_id, tenant_id, property_name, key, id`` -- not just ``key,
    id``. Postgres does not extend index pathkeys through a ``col IS
    NULL`` qualifier the way it does through ``col = :value`` (``IS NULL``
    is not a btree equality-strategy operator, so it never becomes an
    EquivalenceClass member the planner can use to skip a leading index
    column in the pathkey match), so the ``tenant_id IS NULL`` arm's
    output would otherwise not be recognized as index-ordered at all --
    measured: a full Seq/Index Scan of the whole property plus an
    external-merge Sort per chunk, regardless of chunk size or cursor
    position. Listing every index column in ``ORDER BY`` explicitly sidesteps
    that: the index's own output pathkeys are matched against the query's
    requested pathkeys column-by-column. The number and date indexes end in
    ``id``, so their scans need no sort at all; the text index ends in the
    key, so its scan adds a cheap in-memory ``Incremental Sort`` over only the
    tied ``key`` groups within one chunk.

    The keyset position is ``(key, id)``, not ``key`` alone: ``id`` (the
    row's own primary key) is a real total order, so a chunk boundary
    landing inside a run of tied ``key`` values (however large) still has
    an exact, resumable position -- no separate "degenerate boundary"
    handling is needed.
    """

    from sqlmodel import col as sm_col

    from backend.models.knowledge.ontology_property_values import OntologyPropertyValue

    name_col = sm_col(OntologyPropertyValue.property_name)
    entity_id_col = sm_col(OntologyPropertyValue.entity_id)
    id_col = sm_col(OntologyPropertyValue.id)
    project_id_col = sm_col(OntologyPropertyValue.project_id)
    tenant_id_col = sm_col(OntologyPropertyValue.tenant_id)
    value_col: Any
    if value_type == "number":
        value_col = sm_col(OntologyPropertyValue.value_number)
        key_expr = value_col
    elif value_type == "date":
        value_col = sm_col(OntologyPropertyValue.value_date)
        key_expr = value_col
    else:
        value_col = sm_col(OntologyPropertyValue.value_text)
        key_expr = sa.func.md5(value_col)

    cursor_position = (
        sa.tuple_(sa.literal(cursor[0]), sa.literal(cursor[1])) if cursor is not None else None
    )
    value_row_clauses = scope.value_row_clauses()

    def _arm(tenant_condition: Any) -> Any:
        stmt = sa.select(
            value_col.label("value"),
            entity_id_col.label("entity_id"),
            id_col.label("id"),
            key_expr.label("key"),
        ).where(
            name_col == name,
            value_col.is_not(None),
            project_id_col == project_id,
            tenant_condition,
            # Facets count entity values; relationship rows never join.
            entity_id_col.is_not(None),
            *value_row_clauses,
        )
        if cursor_position is not None:
            stmt = stmt.where(sa.tuple_(key_expr, id_col) > cursor_position)
        # Every index column, not just (key, id): see the docstring above
        # for why the constant leading columns must be spelled out, not
        # left for the planner to skip via equivalence-class reasoning
        # that never fires for the tenant_id IS NULL arm.
        return stmt.order_by(
            project_id_col.asc(),
            tenant_id_col.asc(),
            name_col.asc(),
            key_expr.asc(),
            id_col.asc(),
        ).limit(chunk_rows)

    if tenant_id is None:
        candidate_stmt = _arm(tenant_id_col.is_(None))
    else:
        unioned = sa.union_all(
            _arm(tenant_id_col.is_(None)), _arm(tenant_id_col == tenant_id)
        ).subquery()
        candidate_stmt = (
            sa.select(unioned.c.value, unioned.c.entity_id, unioned.c.id, unioned.c.key)
            .order_by(unioned.c.key.asc(), unioned.c.id.asc())
            .limit(chunk_rows)
        )

    candidates = session.execute(candidate_stmt).all()
    entity_ids = {row[1] for row in candidates if row[1] not in retired_member_ids}
    ios = _chunk_ios(value_type, len(candidates), len(entity_ids))
    if not candidates:
        return [], cursor, True, ios
    exhausted = len(candidates) < chunk_rows
    next_cursor = (candidates[-1][3], candidates[-1][2])  # (key, id) of the last row

    # Step 2: the entity half of the same scope every live and cached read
    # uses, for just this chunk's entities.
    visible_entities = scope.visible_entity_ids(session, entity_ids)
    kept_values = [row[0] for row in candidates if row[1] in visible_entities]
    return kept_values, next_cursor, exhausted, ios


def _chunk_ios(value_type: str, rows: int, entities: int) -> float:
    """Blocks a chunk reads with a cold cache, for the pacer.

    Number and date rows come from the covering index, many to a block; text
    rows are fetched from the heap one by one. Each distinct entity is one
    probe of the entity index.
    """

    rows_per_block = _COVERED_ROWS_PER_BLOCK if value_type in ("number", "date") else 1
    return max(1.0, rows / rows_per_block + entities)


def _accumulate(acc: _Accumulator, value_type: str, rows: list[Any]) -> None:
    acc.count += len(rows)
    if value_type == "number":
        for value in rows:
            if acc.min_number is None or value < acc.min_number:
                acc.min_number = value
            if acc.max_number is None or value > acc.max_number:
                acc.max_number = value
    elif value_type == "date":
        for value in rows:
            if acc.min_date is None or value < acc.min_date:
                acc.min_date = value
            if acc.max_date is None or value > acc.max_date:
                acc.max_date = value
    else:
        for value in rows:
            acc.value_counts[value] = acc.value_counts.get(value, 0) + 1
        _evict_text_working_set(acc)


def _evict_text_working_set(acc: _Accumulator) -> None:
    if len(acc.value_counts) <= TEXT_WORKING_SET_CAP:
        return
    kept = sorted(acc.value_counts.items(), key=lambda item: (-item[1], item[0]))[
        :TEXT_WORKING_SET_CAP
    ]
    acc.value_counts = dict(kept)


def _persist_progress(
    session: Session,
    project_id: uuid.UUID,
    policy_scope: str,
    definition: Any,
    acc: _Accumulator,
    cursor: Any,
    captured_generation: int,
    *,
    dirty: bool = True,
    still_accumulating: bool = True,
) -> bool:
    """Write interim chunk progress. Returns False if a dirty-mark bumped the
    row's generation since this accumulation started (see module docstring)
    -- the caller must discard the accumulation, not retry this write.

    ``still_accumulating=True`` (the default, every interim call between
    chunks of the SAME pass) leaves ``accumulating_generation`` untouched
    -- still set from the capture step, correctly signaling this property
    is still being worked on. The one call where a pass ends without
    finishing (the wall-clock/chunk budget ran out) passes
    ``still_accumulating=False``: nobody is working on this property again
    until the next dispatched refresh picks it up, so
    ``accumulating_generation`` clears back to ``NULL`` -- see
    ``_NEEDS_MARK``.
    """

    top_values = None
    if definition.value_type not in ("number", "date"):
        top_values = [
            {"value": value, "count": count}
            for value, count in sorted(
                acc.value_counts.items(), key=lambda item: (-item[1], item[0])
            )[:TEXT_WORKING_SET_CAP]
        ]
    values: dict[str, Any] = {
        "project_id": project_id,
        "property_name": definition.name,
        "value_type": definition.value_type,
        "policy_scope": policy_scope,
        "dirty": dirty,
        "progress_cursor": (
            _cursor_to_text(cursor, definition.value_type) if cursor is not None else None
        ),
        "staging_count": acc.count,
        "staging_min_number": acc.min_number,
        "staging_max_number": acc.max_number,
        "staging_min_date": acc.min_date,
        "staging_max_date": acc.max_date,
        "staging_top_values": top_values,
        # Deliberately absent: "count" (NOT NULL) needs a value on a
        # first-ever INSERT only -- 0, a safe placeholder since a row this
        # function writes is never complete=True (still the column
        # default/prior value) and so never served as if real. "complete"
        # is likewise absent so an UPDATE never regresses an
        # already-complete row back to incomplete while its dirty
        # recompute is still in flight -- it stays servable (stale-with
        # -as_of) throughout, per read_cached_facets. "dirty_generation"
        # is also absent -- this write never changes it, only a
        # dirty-marking write does; the compare-and-set below only reads it.
    }
    if not still_accumulating:
        values["accumulating_generation"] = None
    insert_only = {"count": 0}
    return _upsert(
        session,
        {**values, **insert_only},
        update_columns=set(values) - {"project_id", "property_name", "policy_scope"},
        captured_generation=captured_generation,
    )


def _publish(
    session: Session,
    *,
    project_id: uuid.UUID,
    policy_scope: str,
    definition: Any,
    acc: _Accumulator,
    top_values_limit: int,
    captured_generation: int,
) -> bool:
    """Write the completed aggregate and clear dirty. Returns False if a
    dirty-mark bumped the row's generation since this accumulation started
    (see module docstring) -- the caller must discard, not publish; the row
    stays dirty at its new generation for the next pass to recompute."""

    top_values = None
    if definition.value_type not in ("number", "date"):
        top_values = [
            {"value": value, "count": count}
            for value, count in sorted(
                acc.value_counts.items(), key=lambda item: (-item[1], item[0])
            )[: max(1, min(top_values_limit, STORED_TOP_VALUES_CAP))]
        ]
    values: dict[str, Any] = {
        "project_id": project_id,
        "property_name": definition.name,
        "value_type": definition.value_type,
        "policy_scope": policy_scope,
        "count": acc.count,
        "min_number": acc.min_number,
        "max_number": acc.max_number,
        "min_date": acc.min_date,
        "max_date": acc.max_date,
        "top_values": top_values,
        "computed_at": utcnow(),
        "dirty": False,
        "complete": True,
        "algorithm_version": FACET_ALGORITHM_VERSION,
        "progress_cursor": None,
        "staging_count": None,
        "staging_min_number": None,
        "staging_max_number": None,
        "staging_min_date": None,
        "staging_max_date": None,
        "staging_top_values": None,
        "carrier_count": None,
        "carrier_hash": None,
        # This pass is done with the property -- see _NEEDS_MARK.
        "accumulating_generation": None,
    }
    # A draining older worker must not overwrite a v2 row and leave it marked
    # current. The database trigger admits v2 publications only in this scope.
    session.execute(sa.text("SET LOCAL lodge.facet_write_version = '2'"))
    return _upsert(
        session,
        values,
        update_columns=set(values) - {"project_id", "property_name", "policy_scope"},
        captured_generation=captured_generation,
    )


def _upsert(
    session: Session,
    values: dict[str, Any],
    *,
    update_columns: set[str],
    captured_generation: int | None = None,
) -> bool:
    """Insert, or update on conflict. Returns True if the row was written.

    ``captured_generation``, when given, gates the UPDATE arm only (a
    genuine first-ever INSERT for this property always succeeds -- nothing
    can have dirty-marked a row that does not exist yet, see the module
    docstring): ``ON CONFLICT ... DO UPDATE ... WHERE dirty_generation =
    :captured``. A mismatch means the row's generation moved on since this
    accumulation started; Postgres then does nothing for that row (neither
    insert nor update), and this returns False.
    """

    stmt = pg_insert(OntologyPropertyFacetSummary).values(**values)
    update = {key: getattr(stmt.excluded, key) for key in update_columns}
    conflict_kwargs: dict[str, Any] = {
        "index_elements": ["project_id", "policy_scope", "property_name"],
        "set_": update,
    }
    if captured_generation is not None:
        conflict_kwargs["where"] = (
            col(OntologyPropertyFacetSummary.dirty_generation) == captured_generation
        )
    stmt = stmt.on_conflict_do_update(**conflict_kwargs)
    from typing import cast

    from sqlalchemy.engine import CursorResult

    result = cast("CursorResult[Any]", session.execute(stmt))
    return bool(result.rowcount)


def _pace_outside_transaction(session: Session, pacer: Any, ios: float) -> None:
    """Pay the pacer for a chunk with no transaction open.

    A pause backs off up to minutes under I/O pressure. A read transaction
    left open across it keeps its relation locks, so a migration's DDL on
    ``entities`` queues behind it and every later query queues behind the
    DDL, and keeps its snapshot, holding back vacuum on hot tables. Prod
    showed these as owner sessions idle in transaction at
    ``RELEASE SAVEPOINT`` (Oct 2026). Every write of the pass is committed
    before a chunk is read, so ending the transaction discards only reads.
    """

    session.rollback()
    pacer.after_batch(ios, checkpoint=lambda: None)


def _default_pacer() -> Any:
    """The same pacing mechanism Main compaction uses, at its own IOPS share.

    Constructed lazily (not at import time) so a test or a tool that never
    refreshes a real project never pays for settings/DB setup.
    """

    from backend.config import settings
    from backend.core.runtime.sessions import progress_session
    from backend.modules.project_branches.compaction_pacing import (
        CompactionPacer,
        PacingPolicy,
        PressureSampler,
    )

    policy = PacingPolicy.from_settings(settings)
    # The pressure query runs on the side pool, never inside the refresh's
    # own work session -- same split as main compaction.
    return CompactionPacer(policy, PressureSampler(progress_session))


__all__ = [
    "CHUNK_ROWS",
    "MAX_SECONDS_PER_PROPERTY_PER_PASS",
    "PER_CHUNK_STATEMENT_TIMEOUT_MS",
    "RefreshReport",
    "STORED_TOP_VALUES_CAP",
    "cache_eligible",
    "mark_project_facet_summary_dirty",
    "mark_project_properties_facet_summary_dirty",
    "read_cached_facets",
    "refresh_project_facet_summary",
]
