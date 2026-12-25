"""The only writer of ``entity_geo_positions``.

Placement is a derived sidecar of ``entities.properties`` + ``entity_type`` and,
for a type that declares ``geo_track_binding``, the entity's latest native
location observation. Every path that changes any of those has to land here.
The helpers below are the whole surface:

``sync_geo_positions_for_entities``
    the per-entity path, used by property-value sync, typed effects, and every
    bulk writer that already holds ``Entity`` rows (reclassification, tabular
    cleanup). Handles all four transitions in one pass: newly bound, changed
    coordinates, reclassified out of a bound type, and archived. It never
    reads placement rows: at most one ``INSERT ... ON CONFLICT DO UPDATE`` and
    one ``DELETE`` per call, whatever the batch size, plus the location-history
    read for each type in the batch that keeps one.
``place_entities_for_type`` / ``unplace_entities_for_type``
    the type path, run in the same transaction as a ``geo_binding`` write so
    the map is correct the instant the binding is saved.
``place_entity_type_page``
    the resumable half of the type path, for types above
    ``GEO_INLINE_PLACEMENT_LIMIT``. One bounded slice per call, cursor out, and
    ``place_entities_for_type`` is this run to completion -- so there is one
    placement loop here, not one per caller.
``delete_geo_positions_for_entity_ids``
    the removal path for writers that only learn the entity ids (bulk archive).

No path writes a coordinate the data did not contain, and no path removes a row
without a reason: a non-``placed`` row records WHY, which is what the per-type
placement report reads.

Branch behaviour is mostly ambient. Reads of ``entity_geo_positions`` are
exact-branch-scoped (it is in ``EXACT_BRANCH_SCOPE_TABLES``) and inserts are
stamped with the checked-out branch at flush, so a branch resolves and stores
its own placement for the entities it can see, and Main is untouched. The
DELETE is the exception: it states its branch predicate itself, because the
bulk-DML guard stands down inside a branch merge and that is a path this module
is reached from. The two paths that DO need special casing are elsewhere and
named in their own modules: ``copy_on_write`` clones a placement onto an entity
working copy, and branch merge promotes branch rows onto Main identities.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, cast

from sqlalchemy import func, or_
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlmodel import Session, col, delete, select

from backend.core.ontology.branch_scope import branch_scope_clause, current_project_branch_id
from backend.core.ontology.branch_visibility import owned_by_clause
from backend.models.base import new_uuid, utcnow
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_geo_positions import (
    PLACEMENT_REASON_NO_LOCATION_HISTORY,
    EntityGeoPosition,
)
from backend.modules.ontology.geo.bindings import GeoBinding, geo_binding_from_config
from backend.modules.ontology.geo.elevation import GroundElevationSampler, sampler_from_settings
from backend.modules.ontology.geo.elevation_enqueue import request_ground_elevation_fill
from backend.modules.ontology.geo.history_positions import (
    GeoHistoryPositions,
    history_positions_for_entities,
)
from backend.modules.ontology.geo.placement import Placement, resolve_entity_placement
from backend.modules.ontology.geo.track_bindings import geo_track_bindings_for_project

# Chunk for streamed passes. Bounds memory, not total work.
GEO_PLACEMENT_CHUNK = 500

# The hard bound on placement work done inside one request, mirroring
# ``_ENTITY_PROPERTY_RENAME_CAP`` for the property-rename endpoint. Declaring a
# binding on a type at or below this count places every entity in the same
# transaction, so the map is correct the moment the type is saved. Above it the
# type write is REFUSED rather than committing a binding whose entities are
# silently unplaced; the operator runs the ops backfill, which has no request
# to time out. There is deliberately no "queued" state: a placement job that
# does not exist cannot report progress, and a half-placed map is exactly the
# silently-wrong-map failure this feature exists to prevent.
GEO_INLINE_PLACEMENT_LIMIT = 20_000

# How many entities one resumable placement call handles before returning its
# cursor. Well under GEO_INLINE_PLACEMENT_LIMIT on purpose: the point of the
# paginated path is that no single transaction is long, so the budget is sized
# for a short call the caller repeats, not for finishing in as few calls as
# possible.
GEO_PLACEMENT_PAGE = 5_000


class GeoPlacementTooLargeError(ValueError):
    """A type has more entities than may be placed inside one request."""


@dataclass(frozen=True)
class GeoPlacementPage:
    """What one resumable placement call did and where the next one resumes.

    ``placed`` counts entities visited, ``changed`` counts placement rows
    actually written -- they differ on a re-run over already-placed rows, which
    is the case that proves resuming is safe.

    ``done`` is derived rather than stored: "no cursor to resume from" and
    "finished" are the same fact, and holding both invites a path that sets one
    without the other.
    """

    placed: int
    changed: int
    next_after_id: uuid.UUID | None

    @property
    def done(self) -> bool:
        return self.next_after_id is None


def sync_geo_positions_for_entities(
    session: Session,
    entities: Iterable[Entity],
    *,
    bindings_by_type: Mapping[str, GeoBinding],
    existing_by_entity: Mapping[uuid.UUID, EntityGeoPosition] | None = None,
    sampler: GroundElevationSampler | None = None,
) -> int:
    """Bring the placement rows for ``entities`` in line with where they are.

    One placement rule, for every caller: a value on the entity wins; a type
    that keeps location history fills a bound coordinate the property bag
    lacks from the entity's latest known place; an entity with neither is
    ``missing`` for ``no_location_history``, unless its history lives in a
    DataTable this read does not cover.

    Returns the number of rows created, updated or deleted. ``entities`` must
    already be writable in the current scope (branch working copies taken).

    Cost. Placement rows are never read: one upsert for the entities that
    place, one delete for the ones that no longer do. The declarations come
    from a per-session cache. Only a type that keeps location history reads
    anything more, and then the batch pays ``history_positions_for_entities``
    once per such type -- a few indexed statements, on the per-entity path a
    few per entity. A type without history pays nothing extra.

    ``existing_by_entity`` is an optional HINT, not a source of truth. A caller
    that already holds the rows can pass them so identical placements are
    dropped before the statement is built; the upsert's own ``WHERE`` reaches
    the same conclusion for callers that do not. Rows named in the hint are
    expired after a write so the caller's copies cannot go stale against what
    the database now holds.

    ``sampler`` is how GROUND ELEVATION gets written, and it is absent by
    default on purpose -- see the comment where it is defaulted. Sampling does
    network I/O, this function is on the per-entity write path, and the two do
    not belong in one transaction. The bulk type paths pass one; every other
    caller leaves elevation exactly as it found it.
    """

    rows = list(entities)
    if not rows or not bindings_by_type:
        # An unbound project does no placement work at all. Removal when the
        # LAST binding disappears is not this path's job: clearing a binding
        # runs ``unplace_entities_for_type`` in the same transaction.
        return 0

    now = utcnow()
    branch_id = current_project_branch_id()
    # NO SAMPLER BY DEFAULT, AND THIS PATH MUST NOT ACQUIRE ONE. This function
    # is reached from ``sync_entity_property_values``, which runs on every
    # entity create and every merge, so a sampler here would put an external
    # HTTP host inside the transaction of every ontology write. Every bound on
    # that -- a timeout, a cache, a fail-soft -- leaves the shape unchanged: a
    # write transaction held open across network I/O it does not control, on a
    # path a large merge walks. A blocked write can queue every reader behind it
    # in FIFO order.
    #
    # So elevation is sampled only by callers that pass a sampler explicitly:
    # the bulk type paths and the ops backfill, none of which sit under a
    # request. Rows written here keep whatever elevation they had, and new ones
    # get NULL -- which already means "not known yet" and is already what every
    # reader has to handle.
    sampler = GroundElevationSampler(None) if sampler is None else sampler
    history_by_type = _history_by_type(session, rows, bindings_by_type)
    upserts: list[dict[str, Any]] = []
    hinted_rows: list[EntityGeoPosition] = []
    stale_ids: list[uuid.UUID] = []
    for entity in rows:
        binding = bindings_by_type.get(entity.entity_type)
        if binding is None or entity.archived_at is not None:
            # Reclassified out of a bound type, or archived. An archived entity
            # is excluded from the projection, so a surviving ``placed`` row
            # would only ever inflate the placement report. Deleted without
            # first checking whether a row exists: the check WAS the query this
            # function no longer makes, and a delete that matches nothing is an
            # index probe that writes no WAL.
            if existing_by_entity is None or entity.id in existing_by_entity:
                stale_ids.append(entity.id)
            continue
        history = history_by_type.get(entity.entity_type)
        placement = (
            resolve_entity_placement(entity.properties, binding)
            if history is None or entity.id in history.datatable_backed
            else resolve_entity_placement(
                entity.properties,
                binding,
                history=history.get(entity.id),
                missing_reason=PLACEMENT_REASON_NO_LOCATION_HISTORY,
            )
        )
        elevation = sampler.sample(placement.lat, placement.lon)
        hint = existing_by_entity.get(entity.id) if existing_by_entity is not None else None
        if hint is not None:
            if not _placement_differs(
                hint,
                binding,
                placement,
                elevation,
                compare_elevation=sampler.authoritative,
            ):
                continue
            hinted_rows.append(hint)
        upserts.append(
            _placement_values(
                entity,
                binding,
                placement,
                elevation,
                branch_id=branch_id,
                now=now,
            )
        )

    changed = 0
    if upserts:
        # Read AFTER the batch: a source that failed partway through must not
        # write the rows it did reach as authoritative and the rest as NULL.
        changed += _upsert_placements(session, upserts, write_elevation=sampler.authoritative)
        # Ask for the elevations this path deliberately did not fetch. Costs
        # one set insertion here and one message after commit however many rows
        # moved; a deployment with no terrain source asks for nothing at all,
        # because there would be nothing for the worker to do.
        if any(values.get("ground_elevation_m") is None for values in upserts) and (
            _terrain_is_configured()
        ):
            request_ground_elevation_fill(session, rows[0].project_id)
        for hinted in hinted_rows:
            session.expire(hinted)
    if stale_ids:
        changed += delete_geo_positions_for_entity_ids(session, stale_ids)
    return changed


TypeScope = tuple[uuid.UUID, uuid.UUID | None, str]


def group_entities_by_type_scope(entities: Iterable[Entity]) -> dict[TypeScope, list[Entity]]:
    """Group entities by (project, tenant, type): the unit a binding is declared for."""
    by_scope: dict[TypeScope, list[Entity]] = {}
    for entity in entities:
        by_scope.setdefault((entity.project_id, entity.tenant_id, entity.entity_type), []).append(
            entity
        )
    return by_scope


def _history_by_type(
    session: Session,
    rows: Sequence[Entity],
    bindings_by_type: Mapping[str, GeoBinding],
) -> dict[str, GeoHistoryPositions]:
    """Latest known place per entity, for each type in the batch that keeps history."""
    history_by_type: dict[str, GeoHistoryPositions] = {}
    placeable = [
        entity
        for entity in rows
        if entity.archived_at is None and entity.entity_type in bindings_by_type
    ]
    for (project_id, tenant_id, entity_type), entities in group_entities_by_type_scope(
        placeable
    ).items():
        history = history_positions_for_entities(
            session,
            entities,
            binding=bindings_by_type[entity_type],
            track_binding=geo_track_bindings_for_project(
                session, project_id=project_id, tenant_id=tenant_id
            ).get(entity_type),
            project_id=project_id,
            tenant_id=tenant_id,
        )
        if history is not None:
            history_by_type[entity_type] = history
    return history_by_type


def place_entities_for_type(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    entity_type: str,
    binding: GeoBinding,
    in_request: bool = True,
) -> int:
    """Place every visible entity of one type, in the caller's transaction.

    This is the product path behind declaring or editing a ``geo_binding``, not
    an ops tool: a binding that saves without placing anything reads as an
    empty map with no error to point at.

    Inside a request (``in_request``), raises :class:`GeoPlacementTooLargeError`
    above :data:`GEO_INLINE_PLACEMENT_LIMIT` so the caller's transaction rolls
    back and the binding is not committed half-applied. A branch merge runs in
    a worker and places every entity.
    """

    # The ambient select hook scopes statements that SELECT a mapped entity; a
    # bare ``count()`` names no entity, so the branch clause is explicit here
    # and only here. Without it the cap would be measured against every
    # branch's entities at once.
    count_stmt = (
        select(func.count())
        .select_from(Entity)
        .where(branch_scope_clause(Entity))
        .where(col(Entity.project_id) == project_id)
        .where(_tenant_clause(Entity, tenant_id))
        .where(col(Entity.entity_type) == entity_type)
        .where(col(Entity.archived_at).is_(None))
    )
    entity_count = session.scalar(count_stmt) or 0
    if in_request and entity_count > GEO_INLINE_PLACEMENT_LIMIT:
        # Raised into every surface that writes a binding, so the message names
        # each route as belonging to its own surface rather than telling one
        # caller to use another's parameter. The ops backfill is listed last
        # and qualified: it is Main-scope only and would report success having
        # placed nothing for a caller standing in a branch.
        raise GeoPlacementTooLargeError(
            f"entity type {entity_type!r} has {entity_count} entities, above the "
            f"{GEO_INLINE_PLACEMENT_LIMIT} cap for placing a geo binding inside a "
            "request. The binding must instead be saved with "
            "defer_geo_placement=true and then completed in resumable slices: "
            "over the API, POST /admin/entity-types/{type_id}/place-geometry "
            "until it reports done; from the agent, call "
            "place_entity_type_geometry until it reports done. An operator "
            "working on Main may instead run "
            "backend/scripts/backfills/backfill_entity_geo_positions.py"
        )

    # One loop, driven by the resumable primitive. The inline path is just the
    # paginated one run to completion without letting go of the transaction, so
    # a change to what gets placed -- an added predicate, a different ordering,
    # a new chunk size -- cannot land on one path and miss the other.
    changed = 0
    cursor: uuid.UUID | None = None
    while True:
        page = place_entity_type_page(
            session,
            project_id=project_id,
            tenant_id=tenant_id,
            entity_type=entity_type,
            binding=binding,
            after_id=cursor,
            limit=GEO_PLACEMENT_CHUNK,
        )
        changed += page.changed
        if page.done:
            return changed
        cursor = page.next_after_id


def place_entity_type_page(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    entity_type: str,
    binding: GeoBinding,
    after_id: uuid.UUID | None = None,
    limit: int | None = None,
) -> GeoPlacementPage:
    """Place one bounded slice of a type's entities and report where it stopped.

    The resumable half of :func:`place_entities_for_type`, for the types that
    are too large to place inside one request. The caller drives the cursor and
    commits between calls, so no single transaction is held open across a pass
    that may touch hundreds of thousands of rows -- the same constraint that
    keeps synchronous ontology purge off the agent surface.

    Resuming is safe without any run row to track state because placement is an
    upsert keyed on the entity: re-running a slice that already landed changes
    nothing. A caller that loses its cursor may restart from the beginning and
    pay only the work, never a corrupted map.

    Scope is ambient, exactly as everywhere else in this module: called with a
    branch checked out this places that branch's entities, and called with none
    it places Main. That is what makes this reachable from inside a branch,
    which the ops backfill deliberately is not.

    KEYSET, not OFFSET. ``offset(n)`` makes Postgres walk and discard the n rows
    it already returned, so a resumed pass would be quadratic in the number of
    slices. Resuming from the last id keeps every chunk a single index seek on
    the ordering the query already declares.
    """

    # Read at call time rather than bound as a default argument, so the module
    # constant is the single place the page size is configured (and the one a
    # test can patch) instead of a value frozen at import.
    limit = GEO_PLACEMENT_PAGE if limit is None else limit
    if limit <= 0:
        raise ValueError("limit must be positive")
    bindings_by_type = {entity_type: binding}
    # THE BULK PATH SAMPLES. This is where an external fetch is acceptable: it
    # runs from the type-binding write and the ops backfill rather than from
    # every entity write, it is already a bounded pass the caller drives, and a
    # slow terrain host costs this pass time rather than holding a lock every
    # other writer queues behind.
    #
    # ONE sampler for the page rather than one per chunk: a page is a
    # contiguous slice of one type, so its entities cluster geographically and
    # share DEM tiles heavily, and a sampler per chunk would refetch the same
    # handful of tiles every 500 rows.
    sampler = sampler_from_settings()
    placed = 0
    changed = 0
    cursor = after_id
    while placed < limit:
        requested = min(GEO_PLACEMENT_CHUNK, limit - placed)
        # No explicit branch clause: the ambient select hook scopes any
        # statement that SELECTs a mapped entity, and stating it again here
        # would put the branch overlay's correlated EXISTS in the plan twice.
        stmt = (
            select(Entity)
            .where(col(Entity.project_id) == project_id)
            .where(_tenant_clause(Entity, tenant_id))
            .where(col(Entity.entity_type) == entity_type)
            .where(col(Entity.archived_at).is_(None))
            .order_by(col(Entity.id))
            .limit(requested)
        )
        if cursor is not None:
            stmt = stmt.where(col(Entity.id) > cursor)
        entities = list(session.scalars(stmt))
        if not entities:
            return GeoPlacementPage(placed=placed, changed=changed, next_after_id=None)
        changed += sync_geo_positions_for_entities(
            session,
            entities,
            bindings_by_type=bindings_by_type,
            sampler=sampler,
        )
        session.flush()
        placed += len(entities)
        cursor = entities[-1].id
        if len(entities) < requested:
            # A short chunk proves there is nothing after it, so the pass ends
            # here rather than spending another round trip to read zero rows.
            return GeoPlacementPage(placed=placed, changed=changed, next_after_id=None)

    # Budget exhausted on a full chunk, so rows may remain. Handing back the
    # cursor costs the caller one more call at worst; claiming completion here
    # would leave the map silently short, which is the failure this module
    # exists to prevent.
    return GeoPlacementPage(placed=placed, changed=changed, next_after_id=cursor)


class GeoBindingNotDeclaredError(ValueError):
    """A placement pass was asked for on a type that declares no binding."""


def place_type_definition_page(
    session: Session,
    *,
    row: Any,
    project_id: uuid.UUID,
    after_id: uuid.UUID | None = None,
    limit: int | None = None,
) -> GeoPlacementPage:
    """One placement slice for an entity-type definition row.

    The whole of what a caller driving a deferred pass has to do, so the admin
    API and the agent tool share it rather than each restating the binding
    lookup, the unbound refusal, and the tenant rule. That last one is the
    reason this exists: ``tenant_id`` comes from the DEFINITION, because legacy
    projects mix NULL-tenant and tenanted definitions and placing under the
    wrong scope writes rows the product cannot read back. A rule that subtle
    should be written once.

    Raises :class:`GeoBindingNotDeclaredError` when the type is unbound, which
    each caller maps to its own vocabulary -- reporting a completed pass for a
    type nobody ever bound would say the map is finished when nothing was
    declared.
    """

    binding = geo_binding_from_config(row.geo_binding)
    if binding is None:
        raise GeoBindingNotDeclaredError(
            f"entity type {row.name!r} has no geo_binding, so there is nothing to place; "
            "declare one first"
        )
    return place_entity_type_page(
        session,
        project_id=project_id,
        tenant_id=row.tenant_id,
        entity_type=row.name,
        binding=binding,
        after_id=after_id,
        limit=limit,
    )


def unplace_entities_for_type(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    entity_type: str,
) -> int:
    """Remove every placement row for one type, after its binding was cleared.

    Unbinding a type must take its entities off the map immediately. Leaving
    the rows would keep them rendering under a binding the operator deleted.
    """

    # Keyset for the same reason ``place_entities_for_type`` uses one, and the
    # cost here is worse: this loop has no ``GEO_INLINE_PLACEMENT_LIMIT`` cap,
    # so clearing a binding on a million-entity type ran ~2,000 statements
    # whose scan cost grew linearly with how far in they were. Resuming from
    # the last id makes every chunk one index seek.
    removed = 0
    after_id: uuid.UUID | None = None
    while True:
        stmt = (
            select(Entity.id)
            .where(col(Entity.project_id) == project_id)
            .where(_tenant_clause(Entity, tenant_id))
            .where(col(Entity.entity_type) == entity_type)
            .order_by(col(Entity.id))
            .limit(GEO_PLACEMENT_CHUNK)
        )
        if after_id is not None:
            stmt = stmt.where(col(Entity.id) > after_id)
        entity_ids = list(session.scalars(stmt))
        if not entity_ids:
            return removed
        removed += delete_geo_positions_for_entity_ids(session, entity_ids)
        after_id = entity_ids[-1]


def delete_geo_positions_for_entity_ids(
    session: Session,
    entity_ids: Sequence[uuid.UUID],
) -> int:
    """Delete placement rows for the given entities in the current scope.

    The branch predicate is written here rather than left to the bulk-DML
    guard. The guard returns immediately when the session carries
    ``allow_project_branch_promotion`` (``core/ontology/branch_scope_dml``),
    and that is exactly the state a branch merge runs in: promoting a cleared
    ``geo_binding`` calls ``unplace_entities_for_type`` at Main scope through
    ``merge_resources._promote_geo_binding``, so an unpredicated DELETE matched
    on ``entity_id`` alone would empty every SIBLING branch's map as well.
    Same project and tenant, so nothing is disclosed -- it is silent loss of
    another branch's unmerged work, which the merge has no business touching.
    """

    ids = list(dict.fromkeys(entity_ids))
    if not ids:
        return 0
    branch_id = current_project_branch_id()
    branch_clause = owned_by_clause(EntityGeoPosition, branch_id)
    removed = 0
    for offset in range(0, len(ids), GEO_PLACEMENT_CHUNK):
        chunk = ids[offset : offset + GEO_PLACEMENT_CHUNK]
        result = session.execute(
            delete(EntityGeoPosition)
            .where(col(EntityGeoPosition.entity_id).in_(chunk))
            .where(branch_clause)
        )
        removed += cast(Any, result).rowcount or 0
    return removed


def load_geo_positions(
    session: Session,
    entity_ids: Sequence[uuid.UUID],
) -> dict[uuid.UUID, EntityGeoPosition]:
    """Existing placement rows for these entities, keyed by entity id.

    Nothing on the request path calls this: ``sync_geo_positions_for_entities``
    upserts, so it does not need to know what is already there. It stays for
    the ops backfill, which walks committed batches and reports what it found
    before it writes, and for any caller that wants to pass the optional hint.
    """

    ids = list(dict.fromkeys(entity_ids))
    if not ids:
        return {}
    positions: dict[uuid.UUID, EntityGeoPosition] = {}
    for offset in range(0, len(ids), GEO_PLACEMENT_CHUNK):
        chunk = ids[offset : offset + GEO_PLACEMENT_CHUNK]
        for row in session.scalars(
            select(EntityGeoPosition).where(col(EntityGeoPosition.entity_id).in_(chunk))
        ):
            positions[row.entity_id] = row
    return positions


# Everything a resolved placement decides. These are the columns the upsert
# overwrites on conflict AND the columns it compares to decide whether there is
# anything to overwrite.
_PLACEMENT_COLUMNS: tuple[str, ...] = (
    "binding_kind",
    "placement_status",
    "placement_reason",
    "lon",
    "lat",
    "min_lon",
    "min_lat",
    "max_lon",
    "max_lat",
    "geometry_wkt",
    "source_property_names",
)

# The elevation column is NOT in the tuple above, because it is the one column a
# pass may have no opinion about. A pass that could not reach the terrain source
# still has authoritative coordinates, and must correct them without writing its
# ignorance of the elevation over a value a healthy pass established.
_ELEVATION_COLUMN = "ground_elevation_m"


def _terrain_is_configured() -> bool:
    """Whether this deployment samples ground elevation at all.

    Read here rather than left to the worker so the default deployment -- no
    terrain source -- never enqueues a message whose only possible outcome is
    an early return.
    """

    from backend.modules.ontology.geo.elevation import terrain_source_from_settings

    return terrain_source_from_settings() is not None


def _placement_columns(
    binding: GeoBinding, placement: Placement, elevation: float | None
) -> dict[str, Any]:
    """The resolved placement as column values.

    ``elevation`` is passed in rather than sampled here because sampling is I/O
    and this function is called once per entity: the sampler holds the tile
    cache that makes a metro's facilities share one fetch, and it belongs to the
    pass rather than to the row.
    """

    envelope = placement.envelope or (None, None, None, None)
    return {
        "ground_elevation_m": elevation,
        "binding_kind": binding.kind,
        "placement_status": placement.status,
        "placement_reason": placement.reason,
        "lon": placement.lon,
        "lat": placement.lat,
        "min_lon": envelope[0],
        "min_lat": envelope[1],
        "max_lon": envelope[2],
        "max_lat": envelope[3],
        "geometry_wkt": placement.geometry_wkt,
        "source_property_names": binding.source_property_names,
    }


def _placement_differs(
    row: EntityGeoPosition,
    binding: GeoBinding,
    placement: Placement,
    elevation: float | None,
    *,
    compare_elevation: bool,
) -> bool:
    """Whether ``placement`` says anything ``row`` does not already say.

    ``compare_elevation`` is False for a pass that could not reach the terrain
    source. Such a pass has no opinion about elevation, so comparing its None
    against a stored value would report a difference that exists only because
    the DEM host was unreachable, and rewrite the row to say so.
    """

    desired = _placement_columns(binding, placement, elevation)
    if not compare_elevation:
        desired.pop("ground_elevation_m", None)
    return any(getattr(row, name) != value for name, value in desired.items())


def _placement_values(
    entity: Entity,
    binding: GeoBinding,
    placement: Placement,
    elevation: float | None,
    *,
    branch_id: uuid.UUID | None,
    now: datetime,
) -> dict[str, Any]:
    """One row of upsert parameters.

    Every column is named explicitly, including the ones the ORM would have
    defaulted: a Core INSERT does not run the mapper-level hooks, so ``id``,
    the timestamps, ``tenant_id`` and ``project_branch_id`` have to be stated.
    ``project_branch_id`` is the checked-out branch, which is also what the
    bulk-DML branch guard stamps, so the two agree rather than one silently
    overriding the other.
    """

    return {
        "id": new_uuid(),
        "tenant_id": entity.tenant_id,
        "project_id": entity.project_id,
        "project_branch_id": branch_id,
        "entity_id": entity.id,
        "created_at": now,
        "updated_at": now,
        **_placement_columns(binding, placement, elevation),
    }


def _upsert_placements(
    session: Session, values: list[dict[str, Any]], *, write_elevation: bool
) -> int:
    """Insert or correct placement rows in one statement. Returns rows written.

    Conflict target is ``(entity_id, project_branch_id)``, inferred rather than
    named: ``uq_entity_geo_positions_entity_branch`` is a unique INDEX (it
    carries ``NULLS NOT DISTINCT``, so a Main row and a branch working copy of
    the same entity coexist), and Postgres cannot take a bare index name in
    ``ON CONFLICT ON CONSTRAINT``.

    The ``WHERE`` on the DO UPDATE is the load-bearing part, and it is why this
    can replace read-then-compare rather than merely batching it.
    ``network_geo_placement_signature`` folds ``max(updated_at)`` over this
    table, so an unconditional DO UPDATE would touch every row on every entity
    write and re-run the projection's whole placement pass after every
    unrelated edit. Updating only when a resolved column actually moved keeps
    that gate meaning what it says.

    RETURNING is what makes the returned count honest: rows suppressed by that
    ``WHERE`` return nothing, so the length of the result IS the number of rows
    created or corrected.
    """

    insert = pg_insert(EntityGeoPosition)
    excluded = insert.excluded
    table = cast(Any, EntityGeoPosition).__table__
    # A degraded pass writes every column EXCEPT the elevation, so an existing
    # row keeps the height a healthy pass sampled. The inserted value is still
    # carried for rows that do not exist yet: a new row has no prior elevation,
    # and NULL is the honest value for one nothing has sampled.
    columns = (*_PLACEMENT_COLUMNS, _ELEVATION_COLUMN) if write_elevation else _PLACEMENT_COLUMNS
    statement = insert.on_conflict_do_update(
        index_elements=["entity_id", "project_branch_id"],
        set_={
            "updated_at": excluded.updated_at,
            **{name: excluded[name] for name in columns},
        },
        where=or_(*(table.c[name].is_distinct_from(excluded[name]) for name in columns)),
    ).returning(table.c.id)
    return len(session.execute(statement, values).all())


def _tenant_clause(model: type[Entity], tenant_id: uuid.UUID | None) -> Any:
    if tenant_id is None:
        return col(model.tenant_id).is_(None)
    return col(model.tenant_id) == tenant_id


__all__ = [
    "GEO_INLINE_PLACEMENT_LIMIT",
    "GEO_PLACEMENT_CHUNK",
    "GEO_PLACEMENT_PAGE",
    "GeoBindingNotDeclaredError",
    "GeoPlacementPage",
    "GeoPlacementTooLargeError",
    "delete_geo_positions_for_entity_ids",
    "load_geo_positions",
    "place_entities_for_type",
    "place_entity_type_page",
    "place_type_definition_page",
    "sync_geo_positions_for_entities",
    "unplace_entities_for_type",
]
