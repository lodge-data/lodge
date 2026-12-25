"""Regressions for colour-property IDENTITY: keys, freshness, access, embeds.

The encoding is tested next door in ``test_network_graph_binary_color_property``.
What is under test here is everything that decides WHICH artifact a request is
answered with, because every failure in that layer is silent: the bytes are a
valid artifact, the client parses them, the legend renders, and the map is
about some other question than the one that was asked.

Four claims.

*The default key did not move.* A request that names no property produces the
same cache key, the same memory key and the same blob key it produced before
colouring existed. A shifted default key orphans every warm artifact in the
fleet and rebuilds them all on first request.

*A coloured artifact is never served for something else.* Not for a default
request, and not for a request naming a different property. The keys separate
them and the freshness predicates separate them again, on the same
belt-and-braces pattern the projection-space guard uses.

*A restricted entity contributes no colour value.* Packed artifacts keep only
open records, so neither the node nor its colour value is packed. A numeric
value there would be a read oracle on a magnitude some caller may not see.

*The public embed carries neither the array nor the header block.* Both strips
are name-based over a header that is otherwise republished verbatim, so the
payload is re-read before it is returned.
"""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.core.network.projections.binary import constants as binary_constants
from backend.core.network.projections.binary import public_format as public_binary
from backend.core.network.projections.binary.color_property import (
    NODE_COLOR_CODE_ARRAY,
    NODE_COLOR_VALUE_ARRAY,
)
from backend.core.network.projections.binary.exclusion import (
    NO_EXCLUSION,
)
from backend.core.network.projections.binary.keys import (
    _artifact_key,
    _color_artifact_cache_key,
    _window_artifact_cache_key,
    _window_artifact_key,
    _window_memory_cache_key,
)
from backend.core.network.projections.binary.matching import (
    _artifact_matches_projection,
    _window_artifact_matches_projection,
)
from backend.core.network.projections.gated_counts import GatedProjectionCounts
from backend.models.projects.projects import Project
from backend.tests.support.network_binary_color_cache_fixtures import (
    _seed,
)
from backend.tests.support.network_binary_color_cache_fixtures import (
    color_reader as color_reader,
)
from backend.tests.support.network_binary_color_cache_fixtures import (
    member as member,
)
from backend.tests.support.network_binary_color_cache_fixtures import (
    storage as storage,
)

pytestmark = [pytest.mark.unit, pytest.mark.usefixtures("color_reader")]


def test_default_keys_are_unchanged_by_the_colour_dimension(
    db_session: Session,
    project: Project,
) -> None:
    """Warm artifacts across the fleet are addressed by these exact strings."""

    projection, _entities = _seed(db_session, project)

    assert (
        _window_artifact_cache_key(max_nodes=500, max_edges=6000, include_labels=False)
        == "slim:500:6000"
    )
    # Passing the parameter explicitly as ``None`` is the same request as not
    # passing it: the default path has one key, not two.
    assert (
        _window_artifact_cache_key(
            max_nodes=500,
            max_edges=6000,
            include_labels=False,
            color_property=None,
        )
        == "slim:500:6000"
    )
    assert _window_memory_cache_key(
        projection, exclusion_token="", max_nodes=500, max_edges=6000, include_labels=False
    ) == _window_memory_cache_key(
        projection,
        exclusion_token="",
        max_nodes=500,
        max_edges=6000,
        include_labels=False,
        color_property=None,
    )
    assert _artifact_key(projection, "a" * 64) == _artifact_key(
        projection,
        "a" * 64,
        color_property=None,
    )
    assert _window_artifact_key(
        projection,
        "a" * 64,
        max_nodes=500,
        max_edges=6000,
        include_labels=False,
    ) == _window_artifact_key(
        projection,
        "a" * 64,
        max_nodes=500,
        max_edges=6000,
        include_labels=False,
        color_property=None,
    )


def test_every_key_separates_one_property_from_another(
    db_session: Session,
    project: Project,
) -> None:
    """The colour property joins the memory key, the cache key and the blob key.

    All three, because each one alone would serve the wrong bytes: the memory
    cache is consulted first, the metadata entry decides freshness, and the
    blob path is what is actually read.
    """

    projection, _entities = _seed(db_session, project)
    keys = {
        color: (
            _window_artifact_cache_key(
                max_nodes=500,
                max_edges=6000,
                include_labels=False,
                color_property=color,
            ),
            _window_memory_cache_key(
                projection,
                exclusion_token="",
                max_nodes=500,
                max_edges=6000,
                include_labels=False,
                color_property=color,
            ),
            _window_artifact_key(
                projection,
                "a" * 64,
                max_nodes=500,
                max_edges=6000,
                include_labels=False,
                color_property=color,
            ),
            _artifact_key(projection, "a" * 64, color_property=color),
        )
        for color in (None, "tier", "segment")
    }

    assert len({keys[None], keys["tier"], keys["segment"]}) == 3
    for index in range(4):
        assert len({keys[color][index] for color in keys}) == 3

    # The metadata entry key for a full artifact names the property literally,
    # so a stored block says what it holds without a lookup table.
    assert (
        _color_artifact_cache_key(include_labels=True, color_property="tier") == "labels:color=tier"
    )


def test_a_colour_artifact_never_satisfies_another_request(
    db_session: Session,
    project: Project,
) -> None:
    """The second lock, on the same door the keys already close.

    This is the class of bug the space token guards against: an artifact that
    parses, renders and is about the wrong thing. The predicate asserts the
    artifact was packed for exactly the property that was asked for.
    """

    projection, _entities = _seed(db_session, project)
    base = {
        "format": binary_constants.NETWORK_GRAPH_BINARY_FORMAT,
        "graph_signature": projection.graph_signature,
        "layout_algorithm": projection.layout_algorithm,
        "node_count": projection.node_count,
        "edge_count": projection.edge_count,
        "include_labels": True,
        "node_id_encoding": "array",
        "blob_key": "network-graph-projections/blob.bin",
    }
    uncoloured = dict(base)
    from backend.core.network.projections.binary.property_revision import (
        PROPERTY_REVISION_KEY,
        property_revision,
    )

    coloured = {
        **base,
        "color_property_key": "tier",
        PROPERTY_REVISION_KEY: property_revision(projection),
    }

    assert _artifact_matches_projection(uncoloured, projection, exclusion=NO_EXCLUSION)
    assert _artifact_matches_projection(
        coloured, projection, exclusion=NO_EXCLUSION, color_property="tier"
    )
    # The two failures that matter, in both directions.
    assert not _artifact_matches_projection(coloured, projection, exclusion=NO_EXCLUSION)
    assert not _artifact_matches_projection(
        coloured, projection, exclusion=NO_EXCLUSION, color_property="segment"
    )
    assert not _artifact_matches_projection(
        uncoloured, projection, exclusion=NO_EXCLUSION, color_property="tier"
    )

    window_base = {
        "format": binary_constants.NETWORK_GRAPH_BINARY_FORMAT,
        "graph_signature": projection.graph_signature,
        "layout_algorithm": projection.layout_algorithm,
        "include_labels": False,
        "node_id_encoding": "uuid16",
        "max_nodes": 500,
        "max_edges": 6000,
        "node_count": 2,
        "edge_count": 1,
        "blob_key": "network-graph-projections/window.bin",
    }
    window_args = {
        "exclusion": NO_EXCLUSION,
        "max_nodes": 500,
        "max_edges": 6000,
        "include_labels": False,
    }
    assert _window_artifact_matches_projection(window_base, projection, **window_args)
    assert not _window_artifact_matches_projection(
        {**window_base, "color_property_key": "tier"},
        projection,
        **window_args,
    )
    assert not _window_artifact_matches_projection(
        {**window_base, "color_property_key": "tier"},
        projection,
        color_property="segment",
        **window_args,
    )


def test_public_embed_strips_the_colour_array_and_its_header_block() -> None:
    """An embed token holder gets neither the values nor the legend for them.

    The dictionary in the header is itself the disclosure: it names every
    distinct value in the packed window whether or not the array survives, and
    a legend for data that is not in the payload is also simply a lie.
    """

    specs = [
        ["node_x", "float32", 1],
        [NODE_COLOR_CODE_ARRAY, "uint8", 1],
        [NODE_COLOR_VALUE_ARRAY, "float32", 1],
        ["edge_evidence_class", "uint8", 1],
    ]
    arrays = [
        ("float32", b"\x00\x00\x00\x00"),
        ("uint8", b"\x01"),
        ("float32", b"\x00\x00\x00\x00"),
        ("uint8", b"\x01"),
    ]
    kept_specs, kept_arrays = public_binary._strip_internal_arrays(specs, arrays)
    assert [spec[0] for spec in kept_specs] == ["node_x"]
    assert kept_arrays == [("float32", b"\x00\x00\x00\x00")]

    header = public_binary._public_header(
        {
            "project_id": str(uuid.uuid4()),
            binary_constants.COLOR_PROPERTY_HEADER_KEY: {
                "key": "tier",
                "kind": "categorical",
                "values": ["gold", "platinum"],
                "counts": [1, 1],
                "null_count": 0,
            },
            "arrays": specs,
        },
        token=_FakeToken(),
        projection=_FakeProjection(),
        counts=_fake_counts(),
    )
    assert binary_constants.COLOR_PROPERTY_HEADER_KEY not in header
    assert "project_id" not in header


def test_public_header_publishes_only_the_keys_it_names() -> None:
    """A header key nobody considered must not reach an embed by default.

    The header used to be republished verbatim minus a denylist, so every key
    added upstream shipped to unauthenticated viewers unless someone remembered
    the embed file -- which is how ``coordinate_space`` and the geographic
    placement counts arrived there, without anyone deciding to publish them.
    """

    header = public_binary._public_header(
        {
            "format": "v7",
            "node_count": 3,
            "geo_placement": {"placed": 3, "unplaceable": 41},
            "geo_placement_signature": "placement-signature-1",
            "some_field_a_future_builder_adds": "internal",
            "arrays": [["node_x", "float32", 1]],
        },
        token=_FakeToken(),
        projection=_FakeProjection(),
        counts=_fake_counts(entities=3),
    )

    assert header["format"] == "v7"
    assert header["node_count"] == 3
    assert "some_field_a_future_builder_adds" not in header
    assert "geo_placement" not in header
    assert "geo_placement_signature" not in header
    # The two the embed substitutes rather than republishes.
    assert header["projection_id"] == "public"
    assert header["graph_signature"] != _FakeProjection.graph_signature


def test_public_payload_is_re_read_before_it_is_returned() -> None:
    """The strips are name-based, so forgetting must raise, not leak."""

    leaky = public_binary._pack_payload(
        {
            "projection_id": "public",
            binary_constants.COLOR_PROPERTY_HEADER_KEY: {"key": "tier"},
            "arrays": [["node_x", "float32", 1]],
        },
        [("float32", b"\x00\x00\x00\x00")],
    )
    with pytest.raises(RuntimeError, match="carries internal data"):
        public_binary._assert_public_safe(leaky)

    safe = public_binary._pack_payload(
        {"projection_id": "public", "arrays": [["node_x", "float32", 1]]},
        [("float32", b"\x00\x00\x00\x00")],
    )
    assert public_binary._assert_public_safe(safe) == safe


class _FakeToken:
    token_hash = "token-hash"
    id = "token-id"


class _FakeProjection:
    graph_signature = "graph-signature"


def _fake_counts(entities: int = 0) -> GatedProjectionCounts:
    """The gated totals ``_public_header`` substitutes for the size keys."""
    return GatedProjectionCounts(
        entities=entities,
        relationships=0,
        communities=0,
        denied_entity_ids=frozenset(),
        denied_relationship_ids=frozenset(),
    )
