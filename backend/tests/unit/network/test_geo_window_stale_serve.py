"""A stale viewport is served, not withheld.

The projection rotates ``graph_signature`` and the property refresh revision
on every materialization. A project ingesting on a schedule therefore spends
almost all of its time with no CURRENT artifact for any viewport, and the pane
used to poll against builds that kept succeeding and kept being invalidated
before the next poll could collect them.
"""

from __future__ import annotations

from types import SimpleNamespace

from backend.core.network.projections.binary import (
    latest_serviceable_window_artifact,
    window_artifact_describes_same_view,
    window_artifact_is_current,
)
from backend.core.network.projections.binary.constants import (
    NETWORK_GRAPH_BINARY_FORMAT,
    NETWORK_GRAPH_BINARY_WINDOW_METADATA_KEY,
)
from backend.core.network.projections.binary.property_revision import (
    PROPERTY_REVISION_KEY,
)

EXCLUSION = SimpleNamespace(token="excl-1", counts_known=True)
WORLD = (-180.0, -90.0, 180.0, 90.0)


def _artifact(**overrides: object) -> dict:
    artifact = {
        "format": NETWORK_GRAPH_BINARY_FORMAT,
        "layout_algorithm": "multilevel_force_v10",
        "policy_exclusion_token": "excl-1",
        "coordinate_space": "lnglat",
        "geo_placement_signature": "geo-1",
        "bbox_token": "-180.0000,-90.0000,180.0000,90.0000",
        "filters_token": "",
        "include_labels": True,
        "node_id_encoding": "array",
        "blob_key": "blob/a.bin",
        "graph_signature": "sig-current",
        "cached_at": 100.0,
        "max_nodes": 23673,
        "max_edges": 3436,
        "node_count": 3809,
        "edge_count": 2489,
    }
    artifact.update(overrides)
    return artifact


def _projection(**overrides: object) -> SimpleNamespace:
    metadata = {PROPERTY_REVISION_KEY: "rev-current"}
    metadata.update(overrides.pop("metadata_json", {}))  # type: ignore[arg-type]
    return SimpleNamespace(
        graph_signature=overrides.pop("graph_signature", "sig-current"),
        layout_algorithm="multilevel_force_v10",
        geo_placement_signature="geo-1",
        metadata_json=metadata,
        **overrides,
    )


def _windows(*artifacts: dict) -> SimpleNamespace:
    projection = _projection()
    projection.metadata_json[NETWORK_GRAPH_BINARY_WINDOW_METADATA_KEY] = {
        f"key-{index}": artifact for index, artifact in enumerate(artifacts)
    }
    return projection


def _same_view(artifact: dict, projection: SimpleNamespace) -> bool:
    return window_artifact_describes_same_view(
        artifact,
        projection,
        exclusion=EXCLUSION,
        include_labels=True,
        space="lnglat",
        bbox=WORLD,
    )


def test_identity_holds_when_only_the_signature_has_rotated() -> None:
    projection = _projection()
    rotated = _artifact(graph_signature="sig-old")

    assert _same_view(rotated, projection) is True
    assert window_artifact_is_current(rotated, projection) is False


def test_a_rotated_property_revision_is_not_current_either() -> None:
    projection = _projection()
    stale_values = _artifact(**{PROPERTY_REVISION_KEY: "rev-old", "color_property_key": "cii"})

    assert window_artifact_is_current(stale_values, projection, property_filtered=True) is False


def test_a_different_exclusion_is_never_the_same_view() -> None:
    """Currency may be waived. The policy population may not: an artifact
    packed under another exclusion was packed for another set of entities."""

    projection = _projection()
    other_population = _artifact(policy_exclusion_token="excl-2")

    assert _same_view(other_population, projection) is False


def test_a_different_viewport_is_never_the_same_view() -> None:
    projection = _projection()
    elsewhere = _artifact(bbox_token="10.0000,10.0000,20.0000,20.0000")

    assert _same_view(elsewhere, projection) is False


def test_a_different_type_filter_is_never_the_same_view() -> None:
    projection = _projection()
    other_layer = _artifact(filters_token=":flt=abc123")

    assert _same_view(other_layer, projection) is False


def test_the_newest_matching_pack_is_the_one_served() -> None:
    projection = _windows(
        _artifact(graph_signature="sig-older", cached_at=10.0, blob_key="blob/old.bin"),
        _artifact(graph_signature="sig-newer", cached_at=50.0, blob_key="blob/new.bin"),
    )

    served = latest_serviceable_window_artifact(
        projection, exclusion=EXCLUSION, include_labels=True, space="lnglat", bbox=WORLD
    )

    assert served is not None
    assert served["blob_key"] == "blob/new.bin"


def test_nothing_is_served_when_no_pack_describes_this_view() -> None:
    projection = _windows(_artifact(bbox_token="10.0000,10.0000,20.0000,20.0000"))

    assert (
        latest_serviceable_window_artifact(
            projection,
            exclusion=EXCLUSION,
            include_labels=True,
            space="lnglat",
            bbox=WORLD,
        )
        is None
    )
