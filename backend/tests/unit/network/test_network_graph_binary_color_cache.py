"""Color cache hits, eviction and public values preserve the admitted population."""

from __future__ import annotations

from typing import Any

import pytest
from sqlmodel import Session, col, select

from backend.core.network.projections.binary import cache as binary_cache
from backend.core.network.projections.binary import constants as binary_constants
from backend.core.network.projections.binary.cache import (
    ensure_network_graph_binary_artifact,
    ensure_network_graph_binary_window_artifact,
    get_network_graph_binary_artifact_metadata,
)
from backend.core.network.projections.binary.color_property import (
    NODE_COLOR_CODE_ARRAY,
)
from backend.core.network.projections.binary.exclusion import (
    projection_artifact_exclusion,
)
from backend.core.network.projections.windows.space import SPACE_LNGLAT
from backend.models.projects.projects import Project
from backend.models.workspaces.network_graph_projections import (
    NetworkGraphProjection,
)
from backend.tests.support.network_binary_color_cache_fixtures import (
    _HUNTSVILLE_BBOX,
    _CountingStorage,
    _forget_prewarmed_artifacts,
    _header,
    _read_uint_array,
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


def test_each_property_is_its_own_cached_artifact(
    db_session: Session,
    project: Project,
    storage: _CountingStorage,
) -> None:
    """Three requests, three blobs, and the uncoloured one stays warm.

    The default entry keeps its long-standing top-level metadata key, so
    switching a pane to ``tier`` and back does not rebuild the artifact every
    other pane in the process is reading.
    """

    projection, _entities = _seed(db_session, project)
    _forget_prewarmed_artifacts(db_session, projection=projection, storage=storage)

    plain, plain_artifact = ensure_network_graph_binary_artifact(db_session, projection=projection)
    tier, tier_artifact = ensure_network_graph_binary_artifact(
        db_session, projection=projection, color_property="tier"
    )
    segment, segment_artifact = ensure_network_graph_binary_artifact(
        db_session, projection=projection, color_property="segment"
    )
    assert len(storage.put_keys) == 3
    assert len({plain, tier, segment}) == 3
    assert (
        len(
            {
                plain_artifact["blob_key"],
                tier_artifact["blob_key"],
                segment_artifact["blob_key"],
            }
        )
        == 3
    )
    assert "color_property_key" not in plain_artifact
    assert tier_artifact["color_property_key"] == "tier"

    # Every one of the three is now warm, and each request finds its OWN.
    replayed_plain, _ = ensure_network_graph_binary_artifact(db_session, projection=projection)
    replayed_tier, _ = ensure_network_graph_binary_artifact(
        db_session, projection=projection, color_property="tier"
    )
    assert len(storage.put_keys) == 3
    assert replayed_plain == plain
    assert replayed_tier == tier
    assert binary_constants.COLOR_PROPERTY_HEADER_KEY not in _header(plain)
    assert _header(tier)[binary_constants.COLOR_PROPERTY_HEADER_KEY]["key"] == "tier"

    # And the metadata read used for ETag replies separates them too. The
    # fixture's Restricted Site is restricted, so freshness is judged against
    # the projection's REAL open-population identity, exactly as the route
    # resolves it.
    exclusion = projection_artifact_exclusion(db_session, projection=projection)
    assert (
        get_network_graph_binary_artifact_metadata(projection, exclusion=exclusion)
        == plain_artifact
    )
    assert (
        get_network_graph_binary_artifact_metadata(
            projection, exclusion=exclusion, color_property="tier"
        )
        == tier_artifact
    )
    assert (
        get_network_graph_binary_artifact_metadata(
            projection, exclusion=exclusion, color_property="unrequested"
        )
        is None
    )


def test_a_geographic_window_is_keyed_by_property_as_well_as_viewport(
    db_session: Session,
    project: Project,
    storage: _CountingStorage,
) -> None:
    """Both panes read the same artifact, so both pay the same key."""

    projection, _entities = _seed(db_session, project)
    _forget_prewarmed_artifacts(db_session, projection=projection, storage=storage)

    def window(color: str | None) -> tuple[bytes, dict[str, Any]]:
        return ensure_network_graph_binary_window_artifact(
            db_session,
            projection=projection,
            max_nodes=64,
            max_edges=256,
            space=SPACE_LNGLAT,
            bbox=_HUNTSVILLE_BBOX,
            color_property=color,
        )

    plain, _ = window(None)
    tier, tier_artifact = window("tier")
    assert len(storage.put_keys) == 2
    assert plain != tier
    assert tier_artifact["color_property_key"] == "tier"

    # The in-process payload cache is consulted before anything else, so the
    # property has to be in ITS key or a switch replays the previous bytes.
    assert window("tier")[0] == tier
    assert window(None)[0] == plain
    assert len(storage.put_keys) == 2


def test_colour_artifact_metadata_is_bounded_and_evicted_blobs_are_deleted(
    db_session: Session,
    project: Project,
    storage: _CountingStorage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Colour entries multiply with the ontology, so the block is capped.

    A full artifact is the largest blob this cache holds. Left uncapped, a
    project declaring fifty properties would accumulate fifty of them against
    one projection, in a JSONB column that is read and rewritten on every
    graph GET.
    """

    monkeypatch.setattr(binary_cache, "_COLOR_ARTIFACT_METADATA_MAX_ENTRIES", 2)
    projection, _entities = _seed(db_session, project)
    _forget_prewarmed_artifacts(db_session, projection=projection, storage=storage)

    for color in ("tier", "segment", "capacity_units"):
        ensure_network_graph_binary_artifact(
            db_session, projection=projection, color_property=color
        )

    # Nothing is deleted while the metadata write is still uncommitted: the
    # delete is a remote call and the write holds the projection row's lock, so
    # it is deferred out of that window. See ``_delete_superseded_blobs_after_commit``.
    assert storage.deleted_keys == []
    db_session.commit()

    stored = db_session.exec(
        select(col(NetworkGraphProjection.metadata_json)).where(
            col(NetworkGraphProjection.id) == projection.id
        )
    ).one()
    colors = stored[binary_constants.NETWORK_GRAPH_BINARY_COLOR_METADATA_KEY]
    assert len(colors) == 2
    assert len(storage.deleted_keys) == 1
    live_keys = {entry["blob_key"] for entry in colors.values()}
    assert live_keys.isdisjoint(storage.deleted_keys)


def test_a_rolled_back_metadata_write_deletes_nothing(
    db_session: Session,
    project: Project,
    storage: _CountingStorage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An orphaned blob is tolerated; a metadata entry pointing at a deleted one is not.

    Deleting inside the transaction had the ordering backwards: a rollback left
    the surviving metadata naming a blob that had already been deleted, which
    reads as a fresh cache entry and 404s.
    """

    monkeypatch.setattr(binary_cache, "_COLOR_ARTIFACT_METADATA_MAX_ENTRIES", 1)
    projection, _entities = _seed(db_session, project)
    _forget_prewarmed_artifacts(db_session, projection=projection, storage=storage)

    for color in ("tier", "segment"):
        ensure_network_graph_binary_artifact(
            db_session, projection=projection, color_property=color
        )
    db_session.rollback()

    assert storage.deleted_keys == []


def test_a_restricted_entity_contributes_no_colour_value(
    db_session: Session,
    project: Project,
    storage: _CountingStorage,
) -> None:
    """The colour array must not reintroduce what the open-record filter excludes.

    The relational artifact does not pack a restricted entity's node AT ALL --
    its name, id, position, and any colour value are absent. The colour
    dictionary and the numeric domain are computed over the packed population
    only, and the withheld value never reaches either.
    """

    projection, _entities = _seed(db_session, project)
    _forget_prewarmed_artifacts(db_session, projection=projection, storage=storage)

    tier, _ = ensure_network_graph_binary_artifact(
        db_session, projection=projection, color_property="tier"
    )
    header = _header(tier)
    block = header[binary_constants.COLOR_PROPERTY_HEADER_KEY]
    labels = header["node_labels"]
    assert "Restricted Site" not in labels
    assert sorted(labels) == ["Huntsville Plant", "Seattle Depot"]
    # Not in the dictionary, not in the counts, not in the code array.
    assert "platinum" not in block["values"]
    assert block["null_count"] == 0
    codes = _read_uint_array(tier, NODE_COLOR_CODE_ARRAY)
    assert len(codes) == 2

    capacity, _ = ensure_network_graph_binary_artifact(
        db_session, projection=projection, color_property="capacity_units"
    )
    capacity_block = _header(capacity)[binary_constants.COLOR_PROPERTY_HEADER_KEY]
    # 4200 is the largest capacity in the fixture, and it belongs to the
    # excluded entity. If it reached the domain the ramp would silently be an
    # oracle for a value the artifact withholds.
    assert capacity_block["max"] == pytest.approx(900.0)
    assert capacity_block["null_count"] == 0
