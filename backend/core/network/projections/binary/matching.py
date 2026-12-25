"""Freshness predicates for cached packed binary render artifacts.

Two things make these space-aware rather than shared.

The node count. Every predicate asserted ``node_count == projection.node_count``,
which is right when the artifact packs every projected node. A geographic
artifact packs only PLACED nodes, so its count equals ``geo_node_count``,
which is strictly smaller for any project with a single unplaceable entity.
Left alone, every geographic artifact fails its own predicate forever: a
rebuild, a ``storage.put`` and a projection-row UPDATE on every single GET,
with the cache reporting itself as working.

The placement signature. Nothing else in the predicate set observes placement
CONTENT. Correct a mis-geocoded facility and the coordinate changes while
``geo_node_count``, ``graph_signature`` and ``layout_algorithm`` all stay put,
so the warm blob with the wrong position is served forever. Folding
``geo_placement_signature`` in is what makes a coordinate correction visible.

The colour property. Cache keys already separate a coloured artifact from an
uncoloured one, so this is the second lock on the same door -- deliberately,
because the first one is a string built in four places and the failure it
guards is silent. ``_color_property_matches`` asserts the artifact was built
for exactly the property the request named, with ``None`` meaning "built with
no colour array at all". An artifact predating colouring records no key and so
reads as uncoloured, which is what it is.
"""

from __future__ import annotations

from typing import Any

from backend.core.network.projections.binary.constants import (
    NETWORK_GRAPH_BINARY_FORMAT,
    NETWORK_GRAPH_BINARY_OVERVIEW_EDGE_COUNT,
)
from backend.core.network.projections.binary.exclusion import (
    ARTIFACT_EXCLUSION_TOKEN_KEY,
    ArtifactExclusion,
)
from backend.core.network.projections.binary.property_revision import property_artifact_matches
from backend.core.network.projections.binary.window_filters import GeoWindowFilters
from backend.core.network.projections.windows.space import (
    SPACE_LNGLAT,
    SPACE_PROJECTION,
    Space,
    geo_bbox_token,
)
from backend.models.workspaces.network_graph_projections import NetworkGraphProjection


def _expected_packed_node_count(
    projection: NetworkGraphProjection,
    space: Space,
    exclusion: ArtifactExclusion,
) -> int:
    """The node total an artifact of this space is expected to have packed.

    Relational artifacts pack the projection's open records, so the
    expectation subtracts ``exclusion.count``. The geographic count keeps its
    pre-existing accounting (``geo_node_count`` counts every placed node; geo
    serves windows, whose predicate is budget-bounded).
    """

    if not exclusion.counts_known:
        return -1
    if space == SPACE_LNGLAT:
        return projection.geo_node_count
    return max(0, projection.node_count - exclusion.count)


def _space_identity_matches(
    artifact: dict[str, Any],
    projection: NetworkGraphProjection,
    *,
    space: Space,
) -> bool:
    """Space token plus, for geography, the placement it was built from.

    An artifact predating the space token reads as relational, which is what
    it is; that keeps warm relational metadata valid across this change.
    """

    if artifact.get("coordinate_space", SPACE_PROJECTION) != space:
        return False
    if space != SPACE_LNGLAT:
        return True
    return artifact.get("geo_placement_signature") == projection.geo_placement_signature


def _color_property_matches(artifact: dict[str, Any], color_property: str | None) -> bool:
    """The artifact was packed for exactly this colour property, or for none."""

    return artifact.get("color_property_key") == color_property


def _artifact_matches_projection(
    artifact: Any,
    projection: NetworkGraphProjection,
    *,
    exclusion: ArtifactExclusion,
    include_labels: bool = True,
    space: Space = SPACE_PROJECTION,
    color_property: str | None = None,
) -> bool:
    if not isinstance(artifact, dict):
        return False
    edge_count = artifact.get("edge_count")
    return (
        artifact.get("format") == NETWORK_GRAPH_BINARY_FORMAT
        and _color_property_matches(artifact, color_property)
        and property_artifact_matches(artifact, projection)
        and artifact.get("graph_signature") == projection.graph_signature
        and artifact.get("layout_algorithm") == projection.layout_algorithm
        and artifact.get(ARTIFACT_EXCLUSION_TOKEN_KEY, "") == exclusion.token
        and artifact.get("node_count") == _expected_packed_node_count(projection, space, exclusion)
        and _space_identity_matches(artifact, projection, space=space)
        and artifact.get("include_labels", True) is include_labels
        and (include_labels or artifact.get("node_id_encoding") == "uuid16")
        and isinstance(edge_count, int)
        and edge_count <= projection.edge_count
        and isinstance(artifact.get("blob_key"), str)
    )


def _overview_artifact_matches_projection(
    artifact: Any,
    projection: NetworkGraphProjection,
    *,
    exclusion: ArtifactExclusion,
    space: Space = SPACE_PROJECTION,
) -> bool:
    if not isinstance(artifact, dict):
        return False
    edge_count = artifact.get("edge_count")
    return (
        artifact.get("format") == NETWORK_GRAPH_BINARY_FORMAT
        # Neither the overview nor the id map has a colour form: their nodes
        # are aggregates and identifiers rather than entities. Asserting it
        # keeps a future coloured artifact from being served here by accident.
        and _color_property_matches(artifact, None)
        and artifact.get("graph_signature") == projection.graph_signature
        and artifact.get("layout_algorithm") == projection.layout_algorithm
        and artifact.get(ARTIFACT_EXCLUSION_TOKEN_KEY, "") == exclusion.token
        and artifact.get("node_count") == _expected_packed_node_count(projection, space, exclusion)
        and _space_identity_matches(artifact, projection, space=space)
        and artifact.get("render_mode") == "overview"
        and artifact.get("node_id_encoding") == "none"
        and isinstance(edge_count, int)
        and edge_count <= min(projection.edge_count, NETWORK_GRAPH_BINARY_OVERVIEW_EDGE_COUNT)
        and isinstance(artifact.get("blob_key"), str)
    )


def _ids_artifact_matches_projection(
    artifact: Any,
    projection: NetworkGraphProjection,
    *,
    exclusion: ArtifactExclusion,
    space: Space = SPACE_PROJECTION,
) -> bool:
    if not isinstance(artifact, dict):
        return False
    return (
        artifact.get("format") == NETWORK_GRAPH_BINARY_FORMAT
        and _color_property_matches(artifact, None)
        and artifact.get("graph_signature") == projection.graph_signature
        and artifact.get("layout_algorithm") == projection.layout_algorithm
        and artifact.get(ARTIFACT_EXCLUSION_TOKEN_KEY, "") == exclusion.token
        and artifact.get("node_count") == _expected_packed_node_count(projection, space, exclusion)
        and _space_identity_matches(artifact, projection, space=space)
        and artifact.get("edge_count") == 0
        and artifact.get("include_labels") is True
        and artifact.get("render_mode") == "id_map"
        and artifact.get("node_id_encoding") == "uuid16"
        and isinstance(artifact.get("blob_key"), str)
    )


def _window_artifact_matches_projection(
    artifact: Any,
    projection: NetworkGraphProjection,
    *,
    exclusion: ArtifactExclusion,
    max_nodes: int,
    max_edges: int,
    include_labels: bool,
    space: Space = SPACE_PROJECTION,
    bbox: tuple[float, float, float, float] | None = None,
    color_property: str | None = None,
    filters: GeoWindowFilters | None = None,
) -> bool:
    """A window is bbox-scoped, so its node count is bounded, never equal.

    That budget comparison is why this predicate did not fail the way the
    three above did -- and also why it cannot be what keeps a viewport
    honest. The bbox token does that: an artifact built for a different box
    is a different artifact, whatever its counts say.
    """

    return (
        window_artifact_describes_same_view(
            artifact,
            projection,
            exclusion=exclusion,
            include_labels=include_labels,
            space=space,
            bbox=bbox,
            color_property=color_property,
            filters=filters,
        )
        and window_artifact_is_current(
            artifact, projection, property_filtered=bool(filters and filters.prop)
        )
        and artifact.get("max_nodes") == max_nodes
        and artifact.get("max_edges") == max_edges
        and artifact.get("node_count", 0) <= max_nodes
        and artifact.get("edge_count", 0) <= max_edges
    )


def window_artifact_describes_same_view(
    artifact: Any,
    projection: NetworkGraphProjection,
    *,
    exclusion: ArtifactExclusion,
    include_labels: bool,
    space: Space = SPACE_PROJECTION,
    bbox: tuple[float, float, float, float] | None = None,
    color_property: str | None = None,
    filters: GeoWindowFilters | None = None,
) -> bool:
    """Is this an artifact of the SAME view -- ignoring how current it is?

    Split out from the predicate above so a caller can ask the two questions
    separately, because they fail for different reasons and only one of them
    is ever safe to waive. Everything here is identity: the same box, the same
    filters, the same colour channel, the same label encoding, the same
    coordinate space -- and the same open-population identity, which is emphatically
    NOT freshness and never waivable. An artifact packed for a different
    exclusion was packed for a different population.
    """

    if not isinstance(artifact, dict):
        return False
    return (
        exclusion.counts_known
        and artifact.get("format") == NETWORK_GRAPH_BINARY_FORMAT
        and _color_property_matches(artifact, color_property)
        and artifact.get("layout_algorithm") == projection.layout_algorithm
        and artifact.get(ARTIFACT_EXCLUSION_TOKEN_KEY, "") == exclusion.token
        and _space_identity_matches(artifact, projection, space=space)
        and artifact.get("bbox_token", geo_bbox_token(None)) == geo_bbox_token(bbox)
        and artifact.get("filters_token", "") == (filters.cache_token() if filters else "")
        and artifact.get("include_labels", False) is include_labels
        and artifact.get("node_id_encoding") == ("array" if include_labels else "uuid16")
        and isinstance(artifact.get("blob_key"), str)
    )


def window_artifact_is_current(
    artifact: Any,
    projection: NetworkGraphProjection,
    *,
    property_filtered: bool = False,
) -> bool:
    """Does this artifact describe the projection as it stands NOW?

    The two rotating identities, and only those. A project ingesting on a
    schedule rotates both faster than a viewport can be built and fetched, so
    a caller that can honestly say "this is not current" is better served by
    the last good answer than by nothing at all.
    """

    if not isinstance(artifact, dict):
        return False
    return artifact.get(
        "graph_signature"
    ) == projection.graph_signature and property_artifact_matches(
        artifact, projection, property_filtered=property_filtered
    )
