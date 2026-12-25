from __future__ import annotations

import hashlib
import json
import struct
from pathlib import Path

import numpy as np
import pytest

from backend.modules.ontology.geo.site_model_archive import site_model_archive_from_glb
from integrations.isaac_sim.glb_geometry import load_glb_vertices
from integrations.isaac_sim.grounded_rgbd_entity_reconstruction import (
    seed_ownership,
    select_detection,
)
from integrations.isaac_sim.residential_observation_bundle import (
    OBSERVATION_BUNDLE_VERSION,
    sha256_file,
    validate_observation_bundle,
)
from integrations.isaac_sim.residential_reconstruction_evaluator import (
    CANDIDATE_VERSION,
    evaluate_reconstruction,
    validate_candidate,
)
from integrations.isaac_sim.residential_scene_spec import BENCHMARK_ID
from integrations.isaac_sim.rgbd_scene_glb import (
    SceneMeshGroup,
    _capture_mesh,
    backproject_capture,
    write_grouped_scene_glb,
    write_scene_glb,
)


def _glb(vertices: list[tuple[float, float, float]]) -> bytes:
    positions = b"".join(struct.pack("<3f", *vertex) for vertex in vertices)
    document = {
        "asset": {"version": "2.0"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"mesh": 0}],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0}}]}],
        "buffers": [{"byteLength": len(positions)}],
        "bufferViews": [{"buffer": 0, "byteOffset": 0, "byteLength": len(positions)}],
        "accessors": [
            {
                "bufferView": 0,
                "componentType": 5126,
                "count": len(vertices),
                "type": "VEC3",
            }
        ],
    }
    encoded = json.dumps(document, separators=(",", ":")).encode()
    encoded += b" " * (-len(encoded) % 4)
    positions += b"\x00" * (-len(positions) % 4)
    length = 12 + 8 + len(encoded) + 8 + len(positions)
    return (
        b"glTF"
        + struct.pack("<II", 2, length)
        + struct.pack("<I4s", len(encoded), b"JSON")
        + encoded
        + struct.pack("<I4s", len(positions), b"BIN\x00")
        + positions
    )


def _write_observation_bundle(root: Path) -> dict:
    packet = {
        "packet_version": "benchmark.sensor-packet.v1",
        "frame_id": "benchmark_world",
        "captures": [
            {
                "camera_id": "overview",
                "rgb_path": "sensors/overview/rgb.png",
                "depth_path": "sensors/overview/depth.npy",
            }
        ],
    }
    files = {
        "sensor_packet.json": json.dumps(packet).encode(),
        "sensors/overview/rgb.png": b"rgb",
        "sensors/overview/depth.npy": b"depth",
    }
    for relative, content in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    manifest = {
        "schema_version": OBSERVATION_BUNDLE_VERSION,
        "benchmark_id": BENCHMARK_ID,
        "frame_id": "benchmark_world",
        "sensor_packet": "sensor_packet.json",
        "artifacts": {
            relative: {
                "bytes": len(content),
                "sha256": hashlib.sha256(content).hexdigest(),
            }
            for relative, content in files.items()
        },
        "source_attestation": {
            "benchmark_status": "passed",
            "physics_status": "passed",
        },
    }
    (root / "observation_manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return manifest


def _write_candidate(root: Path, observation_root: Path) -> dict:
    geometry = root / "geometry" / "fixture.glb"
    geometry.parent.mkdir(parents=True)
    geometry.write_bytes(
        _glb(
            [
                (0.0, 0.0, 0.0),
                (1.0, 0.0, 0.0),
                (0.0, 1.0, 0.0),
                (0.0, 0.0, 1.0),
                (1.0, 1.0, 1.0),
            ]
        )
    )
    document = {
        "schema_version": CANDIDATE_VERSION,
        "benchmark_id": BENCHMARK_ID,
        "run_id": "test-run",
        "frame_id": "benchmark_world",
        "observation_manifest_sha256": sha256_file(observation_root / "observation_manifest.json"),
        "entities": [
            {
                "candidate_id": "fixture-1",
                "semantic_class": "fixture",
                "label": "Fixture",
                "geometry_file": "geometry/fixture.glb",
                "transform": {
                    "position_m": [0.0, 0.0, 0.0],
                    "orientation_quaternion_xyzw": [0.0, 0.0, 0.0, 1.0],
                },
                "confidence": 0.9,
                "evidence": [{"camera_id": "overview"}],
            }
        ],
    }
    (root / "reconstruction_manifest.json").write_text(json.dumps(document), encoding="utf-8")
    return document


def test_glb_reader_returns_embedded_position_vertices(tmp_path: Path) -> None:
    path = tmp_path / "mesh.glb"
    path.write_bytes(_glb([(1.0, 2.0, 3.0), (-1.0, 0.0, 2.0)]))

    vertices = load_glb_vertices(path)

    np.testing.assert_allclose(vertices, [[1.0, 2.0, 3.0], [-1.0, 0.0, 2.0]])


def test_backprojection_places_center_pixel_on_calibrated_view_ray() -> None:
    capture = {
        "position_m": [1.0, 2.0, 3.0],
        "look_at_m": [2.0, 2.0, 3.0],
        "intrinsics": {
            "resolution_px": [3, 3],
            "fx_px": 1.0,
            "fy_px": 1.0,
            "cx_px": 1.0,
            "cy_px": 1.0,
            "clipping_range_m": [0.1, 10.0],
        },
    }
    depth = np.full((3, 3), 2.0, dtype=np.float32)
    rgb = np.full((3, 3, 3), [255, 128, 0], dtype=np.uint8)

    points, colors, valid = backproject_capture(
        capture=capture,
        depth=depth,
        rgb=rgb,
        stride=1,
    )

    np.testing.assert_allclose(points[1, 1], [3.0, 2.0, 3.0])
    np.testing.assert_allclose(colors[1, 1], [1.0, 128 / 255, 0.0])
    assert valid.all()


def test_capture_mesh_rejects_surfaces_across_depth_discontinuity() -> None:
    points = np.array(
        [
            [[0.0, 0.0, 0.0], [0.1, 0.0, 0.0]],
            [[0.0, 0.1, 0.0], [5.0, 5.0, 5.0]],
        ],
        dtype=np.float32,
    )
    colors = np.ones((2, 2, 3), dtype=np.float32)
    valid = np.ones((2, 2), dtype=bool)

    vertices, _colors, indices = _capture_mesh(
        points,
        colors,
        valid,
        maximum_edge_m=0.2,
    )

    assert len(vertices) == 4
    assert indices.tolist() == [[0, 1, 2]]


def test_grounded_detection_uses_calibrated_world_seed_not_highest_score() -> None:
    points = np.zeros((4, 8, 3), dtype=float)
    points[:, :4, 0] = -2.0
    points[:, 4:, 0] = 2.0
    valid = np.ones((4, 8), dtype=bool)
    boxes = np.asarray([[0.0, 0.0, 4.0, 4.0], [4.0, 0.0, 8.0, 4.0]])
    scores = np.asarray([0.99, 0.60])

    selected = select_detection(
        boxes,
        scores,
        points=points,
        valid=valid,
        seed_m=np.asarray([2.0, 0.0, 0.0]),
        maximum_seed_distance_m=0.5,
    )

    np.testing.assert_array_equal(selected, boxes[1])


def test_seed_ownership_separates_adjacent_entity_observations() -> None:
    points = np.asarray([[[-0.9, 0.0, 0.0], [-0.1, 0.0, 0.0], [0.1, 0.0, 0.0], [0.9, 0.0, 0.0]]])
    seeds = np.asarray([[-0.5, 0.0, 0.0], [0.5, 0.0, 0.0]])

    radii = np.asarray([1.0, 1.0])
    left = seed_ownership(points, seeds_m=seeds, seed_radii_m=radii, entity_index=0)
    right = seed_ownership(points, seeds_m=seeds, seed_radii_m=radii, entity_index=1)

    np.testing.assert_array_equal(left, [[True, True, False, False]])
    np.testing.assert_array_equal(right, ~left)


def test_seed_ownership_keeps_large_support_away_from_small_object() -> None:
    points = np.asarray([[[0.7, 0.0, 0.9], [0.0, 0.0, 0.97]]])
    seeds = np.asarray([[0.0, 0.0, 0.45], [0.0, 0.0, 0.97]])
    radii = np.asarray([1.0, 0.18])

    large_entity = seed_ownership(
        points,
        seeds_m=seeds,
        seed_radii_m=radii,
        entity_index=0,
    )

    np.testing.assert_array_equal(large_entity, [[True, False]])


def test_observed_scene_glb_is_accepted_by_product_ingestion(tmp_path: Path) -> None:
    output = tmp_path / "observed.glb"
    vertices = np.array(
        [[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]],
        dtype=np.float32,
    )
    colors = np.array(
        [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]],
        dtype=np.float32,
    )
    write_scene_glb(
        output,
        [(vertices, colors, np.array([[0, 1, 2]], dtype=np.uint32))],
    )

    archive = site_model_archive_from_glb(output.read_bytes())

    assert sorted(archive.entries) == ["model.glb", "tileset.json"]
    np.testing.assert_allclose(load_glb_vertices(output), vertices)


def test_grouped_scene_glb_preserves_embedded_ontology_identity(tmp_path: Path) -> None:
    output = tmp_path / "entities.glb"
    vertices = np.array(
        [[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]],
        dtype=np.float32,
    )
    mesh = (
        vertices,
        np.ones((3, 3), dtype=np.float32),
        np.array([[0, 1, 2]], dtype=np.uint32),
    )

    write_grouped_scene_glb(
        output,
        [SceneMeshGroup(name="Hospital bed", meshes=[mesh], entity_id="bed-entity")],
    )

    payload = output.read_bytes()
    json_length = struct.unpack_from("<I", payload, 12)[0]
    document = json.loads(payload[20 : 20 + json_length])
    assert document["nodes"] == [
        {
            "mesh": 0,
            "name": "Hospital bed",
            "extras": {"lodgeEntityId": "bed-entity"},
        }
    ]


def test_observation_bundle_rejects_evaluator_truth_reference(tmp_path: Path) -> None:
    manifest = _write_observation_bundle(tmp_path)
    manifest["evaluator_path"] = "evaluator/overview/mask.png"
    (tmp_path / "observation_manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    with pytest.raises(ValueError, match="leaks evaluator-only truth"):
        validate_observation_bundle(tmp_path)


def test_candidate_requires_exact_observation_manifest_hash(tmp_path: Path) -> None:
    observation = tmp_path / "observations"
    candidate = tmp_path / "candidate"
    _write_observation_bundle(observation)
    document = _write_candidate(candidate, observation)
    document["observation_manifest_sha256"] = "0" * 64
    (candidate / "reconstruction_manifest.json").write_text(json.dumps(document), encoding="utf-8")

    with pytest.raises(ValueError, match="not bound to this observation bundle"):
        validate_candidate(candidate, observation)


def test_candidate_rejects_unknown_camera_evidence(tmp_path: Path) -> None:
    observation = tmp_path / "observations"
    candidate = tmp_path / "candidate"
    _write_observation_bundle(observation)
    document = _write_candidate(candidate, observation)
    document["entities"][0]["evidence"] = [{"camera_id": "hidden_camera"}]
    (candidate / "reconstruction_manifest.json").write_text(json.dumps(document), encoding="utf-8")

    with pytest.raises(ValueError, match="unknown camera evidence"):
        validate_candidate(candidate, observation)


def test_perfect_geometry_passes_hidden_truth_thresholds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    observation = tmp_path / "observations"
    candidate = tmp_path / "candidate"
    truth = tmp_path / "truth"
    truth.mkdir()
    _write_observation_bundle(observation)
    _write_candidate(candidate, observation)
    hidden_manifest = {
        "entities": [
            {
                "key": "fixture-truth",
                "semantic_class": "fixture",
                "settled_bounds": {
                    "minimum_m": [0.0, 0.0, 0.0],
                    "maximum_m": [1.0, 1.0, 1.0],
                },
            }
        ]
    }
    monkeypatch.setattr(
        "integrations.isaac_sim.residential_reconstruction_evaluator.validate_manifest",
        lambda *_args, **_kwargs: hidden_manifest,
    )

    report = evaluate_reconstruction(
        truth_dir=truth,
        observation_dir=observation,
        candidate_dir=candidate,
    )

    assert report["status"] == "passed"
    assert report["metrics"]["mean_bounds_iou"] == pytest.approx(1.0)
    assert report["metrics"]["mean_centroid_error_m"] == pytest.approx(0.0)


def test_evaluator_matches_declared_semantic_families_and_excludes_structure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    observation = tmp_path / "observations"
    candidate = tmp_path / "candidate"
    truth = tmp_path / "truth"
    truth.mkdir()
    _write_observation_bundle(observation)
    document = _write_candidate(candidate, observation)
    document["entities"][0]["semantic_class"] = "appliance"
    structural_geometry = candidate / "geometry" / "room.glb"
    structural_geometry.write_bytes(
        _glb(
            [
                (0.0, 0.0, 0.0),
                (2.0, 0.0, 0.0),
                (0.0, 2.0, 0.0),
                (0.0, 0.0, 2.0),
            ]
        )
    )
    document["entities"].append(
        {
            **document["entities"][0],
            "candidate_id": "room-context",
            "semantic_class": "physical_room",
            "label": "Observed room",
            "geometry_file": "geometry/room.glb",
        }
    )
    (candidate / "reconstruction_manifest.json").write_text(json.dumps(document), encoding="utf-8")
    hidden_manifest = {
        "entities": [
            {
                "key": "refrigerator-truth",
                "semantic_class": "refrigerator",
                "settled_bounds": {
                    "minimum_m": [0.0, 0.0, 0.0],
                    "maximum_m": [1.0, 1.0, 1.0],
                },
            }
        ]
    }
    monkeypatch.setattr(
        "integrations.isaac_sim.residential_reconstruction_evaluator.validate_manifest",
        lambda *_args, **_kwargs: hidden_manifest,
    )

    report = evaluate_reconstruction(
        truth_dir=truth,
        observation_dir=observation,
        candidate_dir=candidate,
    )

    assert report["status"] == "passed"
    assert report["metrics"]["candidate_entity_count"] == 1
    assert report["metrics"]["structural_context_entity_count"] == 1
    assert report["matches"][0]["semantic_family"] == "appliance"
