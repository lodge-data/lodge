"""The filter dimension of a packed geographic window's identity.

A window artifact is cached and served to whoever asks next, so anything
that changes its bytes must join every key derived from the request. The
geographic pane's filters (entity types, relationship types, property
filters) change which rows are packed, exactly like ``color_property``
changes which arrays are packed -- so they are carried as one immutable
value with one canonical cache token.

An EMPTY filter set produces an EMPTY token, so unfiltered requests -- the
overwhelmingly common case -- key byte-identically to how they always have
and keep their warm artifacts.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

# The one hop ceiling: the route's validator, the normalizer and the cache
# token all reference this, so an artifact can never be keyed under a hop
# count the resolver did not honour.
GEO_WINDOW_MAX_HOPS = 3


@dataclass(frozen=True)
class GeoWindowFilters:
    """Filters applied to a geographic window request.

    ``prop`` holds the raw ``key:op:value`` wire strings, already validated
    by ``parse_property_filters`` at the route. They are kept in wire form so
    the cache token and the clause builder read the same input.

    ``center_entity_ids`` scopes the window to entities related to ANY of
    the centers within ``hops`` relationship hops (0 is the centers alone) -- "these schools'
    athletes" on a map; multiple centers union their neighbourhoods in
    one traversal. On a map a hop count is a statement about the GRAPH,
    so the builder resolves it over the projection's edges and intersects
    with the placed population; the centers themselves are included when
    placed.
    """

    entity_types: tuple[str, ...] = ()
    relationship_types: tuple[str, ...] = ()
    prop: tuple[str, ...] = ()
    center_entity_ids: tuple[str, ...] = ()
    hops: int = 1

    def __post_init__(self) -> None:
        clamped = max(0, min(int(self.hops), GEO_WINDOW_MAX_HOPS))
        if clamped != self.hops:
            object.__setattr__(self, "hops", clamped)

    def __bool__(self) -> bool:
        return bool(
            self.entity_types or self.relationship_types or self.prop or self.center_entity_ids
        )

    @property
    def filters_nodes(self) -> bool:
        return bool(self.entity_types or self.prop or self.center_entity_ids)

    def cache_token(self) -> str:
        """Canonical key fragment; empty when no filter is set.

        Sorted before hashing: every filter is ANDed (or membership-ORed),
        so ordering carries no meaning and must not fragment the cache.
        """

        if not self:
            return ""
        canonical = "|".join(
            (
                ",".join(sorted(self.entity_types)),
                ",".join(sorted(self.relationship_types)),
                ",".join(sorted(self.prop)),
                ",".join(sorted(self.center_entity_ids)),
                str(self.hops) if self.center_entity_ids else "",
            )
        )
        digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        return f":flt-{digest[:16]}"


def normalized_geo_window_filters(
    *,
    entity_types: list[str] | None,
    relationship_types: list[str] | None,
    prop: list[str] | None,
    center_entity_ids: list[str] | None = None,
    hops: int = 1,
) -> GeoWindowFilters | None:
    """Collapse route params to one carrier; ``None`` when nothing filters."""

    filters = GeoWindowFilters(
        entity_types=tuple(sorted({t for t in entity_types or [] if t})),
        relationship_types=tuple(sorted({t for t in relationship_types or [] if t})),
        prop=tuple(sorted({p for p in prop or [] if p})),
        center_entity_ids=tuple(sorted({c for c in center_entity_ids or [] if c})),
        hops=hops,
    )
    return filters if filters else None
