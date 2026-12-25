#!/usr/bin/env python3
"""Score an observation-derived entity reconstruction against hidden Isaac truth."""

from __future__ import annotations

import argparse
import itertools
import json
import math
from pathlib import Path
from typing import Any

import numpy as np

try:
    from .glb_geometry import load_glb_vertices, transform_matrix
    from .residential_observation_bundle import sha256_file, validate_observation_bundle
    from .residential_scene_spec import (
        BENCHMARK_ID,
        SEMANTIC_CLASS_FAMILIES,
        STRUCTURAL_CANDIDATE_CLASSES,
    )
    from .validate_residential_benchmark import validate_manifest
except ImportError:
    from glb_geometry import load_glb_vertices, transform_matrix
    from residential_observation_bundle import sha256_file, validate_observation_bundle
    from residential_scene_spec import (
        BENCHMARK_ID,
        SEMANTIC_CLASS_FAMILIES,
        STRUCTURAL_CANDIDATE_CLASSES,
    )
    from validate_residential_benchmark import validate_manifest

CANDIDATE_VERSION = "lodge.entity-reconstruction.v1"
REPORT_VERSION = "lodge.reconstruction-evaluation.v1"
MAX_ENTITY_GEOMETRY_BYTES = 256 * 1024 * 1024
PROHIBITED_CANDIDATE_TERMS = ("semantic_segmentation", "evaluator/", "settled_bounds")


def _vector(value: object, *, length: int, label: str) -> list[float]:
    if not isinstance(value, list) or len(value) != length:
        raise ValueError(f"{label} must contain {length} numbers")
    result = [float(item) for item in value]
    if not all(math.isfinite(item) for item in result):
        raise ValueError(f"{label} must contain finite numbers")
    return result


def _bounded_file(root: Path, raw: object) -> Path:
    if not isinstance(raw, str) or not raw.endswith(".glb"):
        raise ValueError("candidate geometry_file must name a GLB file")
    relative = Path(raw)
    if relative.is_absolute() or ".." in relative.parts:
        raise ValueError("candidate geometry_file must be candidate-relative")
    path = (root / relative).resolve()
    if not path.is_relative_to(root.resolve()) or not path.is_file():
        raise ValueError(f"candidate geometry file is unavailable: {raw}")
    if path.stat().st_size <= 0 or path.stat().st_size > MAX_ENTITY_GEOMETRY_BYTES:
        raise ValueError(f"candidate geometry file has an invalid size: {raw}")
    return path


def _candidate_entities(
    candidate_dir: Path,
    document: dict[str, Any],
    *,
    camera_ids: set[str],
) -> list[dict[str, Any]]:
    entities = document.get("entities")
    if not isinstance(entities, list) or not entities:
        raise ValueError("candidate reconstruction has no entities")
    ids: set[str] = set()
    geometry_files: set[Path] = set()
    normalized = []
    for index, raw in enumerate(entities):
        if not isinstance(raw, dict):
            raise ValueError("candidate entity must be an object")
        candidate_id = str(raw.get("candidate_id") or "").strip()
        semantic_class = str(raw.get("semantic_class") or "").strip().casefold()
        label = str(raw.get("label") or candidate_id).strip()
        if not candidate_id or candidate_id in ids:
            raise ValueError("candidate entity identities must be non-empty and unique")
        if not semantic_class or not label:
            raise ValueError(f"candidate entity {candidate_id!r} needs class and label")
        ids.add(candidate_id)
        geometry_path = _bounded_file(candidate_dir, raw.get("geometry_file"))
        if geometry_path in geometry_files:
            raise ValueError("each candidate entity must own separate geometry")
        geometry_files.add(geometry_path)
        transform = raw.get("transform")
        if not isinstance(transform, dict):
            raise ValueError(f"candidate entity {candidate_id!r} needs a transform")
        position = _vector(transform.get("position_m"), length=3, label="position_m")
        orientation = _vector(
            transform.get("orientation_quaternion_xyzw"),
            length=4,
            label="orientation_quaternion_xyzw",
        )
        confidence = float(raw.get("confidence", 0.0))
        if not math.isfinite(confidence) or not 0.0 <= confidence <= 1.0:
            raise ValueError("candidate confidence must be between zero and one")
        evidence = raw.get("evidence")
        if not isinstance(evidence, list) or not evidence:
            raise ValueError(f"candidate entity {candidate_id!r} needs observation evidence")
        evidence_cameras = {
            str(item.get("camera_id") or "") for item in evidence if isinstance(item, dict)
        }
        if not evidence_cameras or not evidence_cameras.issubset(camera_ids):
            raise ValueError(f"candidate entity {candidate_id!r} cites unknown camera evidence")
        vertices = load_glb_vertices(geometry_path)
        placement = transform_matrix(
            {"translation": position, "rotation": orientation, "scale": [1.0, 1.0, 1.0]}
        )
        homogeneous = np.column_stack((vertices, np.ones(len(vertices))))
        world_vertices = (placement @ homogeneous.T).T[:, :3]
        minimum = world_vertices.min(axis=0)
        maximum = world_vertices.max(axis=0)
        normalized.append(
            {
                "candidate_id": candidate_id,
                "semantic_class": semantic_class,
                "label": label,
                "confidence": confidence,
                "geometry_file": str(geometry_path.relative_to(candidate_dir.resolve())),
                "geometry_sha256": sha256_file(geometry_path),
                "vertex_count": len(vertices),
                "minimum_m": minimum,
                "maximum_m": maximum,
                "centroid_m": (minimum + maximum) / 2.0,
                "dimensions_m": maximum - minimum,
            }
        )
    return normalized


def validate_candidate(candidate_dir: Path, observation_dir: Path) -> tuple[dict, list[dict]]:
    candidate_dir = candidate_dir.resolve()
    observation_dir = observation_dir.resolve()
    observation = validate_observation_bundle(observation_dir)
    candidate_path = candidate_dir / "reconstruction_manifest.json"
    document = json.loads(candidate_path.read_text(encoding="utf-8"))
    serialized = json.dumps(document).casefold()
    leaked = [term for term in PROHIBITED_CANDIDATE_TERMS if term in serialized]
    if leaked:
        raise ValueError(f"candidate reconstruction references hidden truth: {leaked}")
    if document.get("schema_version") != CANDIDATE_VERSION:
        raise ValueError("candidate reconstruction schema version is unsupported")
    if document.get("benchmark_id") != BENCHMARK_ID:
        raise ValueError("candidate reconstruction benchmark identity is invalid")
    expected_observation_hash = sha256_file(observation_dir / "observation_manifest.json")
    if document.get("observation_manifest_sha256") != expected_observation_hash:
        raise ValueError("candidate reconstruction is not bound to this observation bundle")
    if document.get("frame_id") != observation.get("frame_id"):
        raise ValueError("candidate reconstruction uses the wrong coordinate frame")
    packet = json.loads((observation_dir / "sensor_packet.json").read_text(encoding="utf-8"))
    camera_ids = {
        str(capture.get("camera_id") or "")
        for capture in packet.get("captures", [])
        if isinstance(capture, dict)
    }
    return document, _candidate_entities(candidate_dir, document, camera_ids=camera_ids)


def _bounds(entity: dict[str, Any]) -> tuple[np.ndarray, np.ndarray]:
    settled = entity.get("settled_bounds")
    if not isinstance(settled, dict):
        raise ValueError("hidden truth entity has no settled bounds")
    minimum = np.asarray(settled.get("minimum_m"), dtype=float)
    maximum = np.asarray(settled.get("maximum_m"), dtype=float)
    if minimum.shape != (3,) or maximum.shape != (3,) or not (maximum > minimum).all():
        raise ValueError("hidden truth entity bounds are invalid")
    return minimum, maximum


def _box_iou(a_min: np.ndarray, a_max: np.ndarray, b_min: np.ndarray, b_max: np.ndarray) -> float:
    intersection = np.maximum(np.minimum(a_max, b_max) - np.maximum(a_min, b_min), 0.0)
    intersection_volume = float(np.prod(intersection))
    union = float(np.prod(a_max - a_min) + np.prod(b_max - b_min) - intersection_volume)
    return intersection_volume / union if union > 0 else 0.0


def _class_matching(
    truth: list[dict[str, Any]], candidates: list[dict[str, Any]]
) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    matched = []
    classes = sorted(
        {_semantic_family(entity.get("semantic_class")) for entity in truth}
        | {_semantic_family(entity["semantic_class"]) for entity in candidates}
    )
    for semantic_class in classes:
        truth_group = [
            entity
            for entity in truth
            if _semantic_family(entity.get("semantic_class")) == semantic_class
        ]
        candidate_group = [
            entity
            for entity in candidates
            if _semantic_family(entity["semantic_class"]) == semantic_class
        ]
        if not truth_group or not candidate_group:
            continue
        smaller, larger = (
            (truth_group, candidate_group)
            if len(truth_group) <= len(candidate_group)
            else (candidate_group, truth_group)
        )
        best: tuple[float, list[tuple[dict, dict]]] | None = None
        for selection in itertools.permutations(larger, len(smaller)):
            pairs = list(zip(smaller, selection, strict=True))
            normalized_pairs = (
                pairs if len(truth_group) <= len(candidate_group) else [(b, a) for a, b in pairs]
            )
            distance = 0.0
            for truth_entity, candidate in normalized_pairs:
                truth_min, truth_max = _bounds(truth_entity)
                distance += float(
                    np.linalg.norm((truth_min + truth_max) / 2.0 - candidate["centroid_m"])
                )
            if best is None or distance < best[0]:
                best = (distance, normalized_pairs)
        assert best is not None
        matched.extend(best[1])
    return matched


def _semantic_family(value: object) -> str:
    semantic_class = str(value or "").strip().casefold()
    return SEMANTIC_CLASS_FAMILIES.get(semantic_class, semantic_class)


def evaluate_reconstruction(
    *, truth_dir: Path, observation_dir: Path, candidate_dir: Path
) -> dict[str, Any]:
    truth_dir = truth_dir.resolve()
    stderr_path = truth_dir.parent / "stderr.log"
    stderr = stderr_path.read_text(encoding="utf-8") if stderr_path.is_file() else ""
    truth_manifest = validate_manifest(truth_dir, stderr)
    candidate_document, candidates = validate_candidate(candidate_dir, observation_dir)
    truth = truth_manifest.get("entities")
    if not isinstance(truth, list) or not truth:
        raise ValueError("hidden benchmark has no truth entities")
    scored_candidates = [
        candidate
        for candidate in candidates
        if candidate["semantic_class"] not in STRUCTURAL_CANDIDATE_CLASSES
    ]
    matches = _class_matching(truth, scored_candidates)
    match_records = []
    for truth_entity, candidate in matches:
        truth_min, truth_max = _bounds(truth_entity)
        truth_dimensions = truth_max - truth_min
        truth_centroid = (truth_min + truth_max) / 2.0
        centroid_error = float(np.linalg.norm(truth_centroid - candidate["centroid_m"]))
        dimension_error = float(
            np.mean(np.abs(candidate["dimensions_m"] - truth_dimensions) / truth_dimensions)
        )
        match_records.append(
            {
                "truth_key": truth_entity.get("key"),
                "candidate_id": candidate["candidate_id"],
                "semantic_class": candidate["semantic_class"],
                "semantic_family": _semantic_family(candidate["semantic_class"]),
                "centroid_error_m": centroid_error,
                "mean_relative_dimension_error": dimension_error,
                "bounds_iou": _box_iou(
                    truth_min, truth_max, candidate["minimum_m"], candidate["maximum_m"]
                ),
                "candidate_vertex_count": candidate["vertex_count"],
                "candidate_geometry_sha256": candidate["geometry_sha256"],
            }
        )
    matched_count = len(match_records)
    recall = matched_count / len(truth)
    precision = matched_count / len(scored_candidates) if scored_candidates else 0.0
    mean_centroid = (
        float(np.mean([record["centroid_error_m"] for record in match_records]))
        if match_records
        else None
    )
    mean_dimension = (
        float(np.mean([record["mean_relative_dimension_error"] for record in match_records]))
        if match_records
        else None
    )
    mean_iou = (
        float(np.mean([record["bounds_iou"] for record in match_records])) if match_records else 0.0
    )
    thresholds = {
        "entity_recall_min": 1.0,
        "entity_precision_min": 1.0,
        "mean_centroid_error_m_max": 0.20,
        "mean_relative_dimension_error_max": 0.25,
        "mean_bounds_iou_min": 0.50,
    }
    passed = (
        recall >= thresholds["entity_recall_min"]
        and precision >= thresholds["entity_precision_min"]
        and mean_centroid is not None
        and mean_centroid <= thresholds["mean_centroid_error_m_max"]
        and mean_dimension is not None
        and mean_dimension <= thresholds["mean_relative_dimension_error_max"]
        and mean_iou >= thresholds["mean_bounds_iou_min"]
    )
    return {
        "schema_version": REPORT_VERSION,
        "benchmark_id": BENCHMARK_ID,
        "status": "passed" if passed else "failed",
        "candidate_run_id": candidate_document.get("run_id"),
        "metrics": {
            "truth_entity_count": len(truth),
            "candidate_entity_count": len(scored_candidates),
            "structural_context_entity_count": len(candidates) - len(scored_candidates),
            "matched_entity_count": matched_count,
            "entity_recall": recall,
            "entity_precision": precision,
            "mean_centroid_error_m": mean_centroid,
            "mean_relative_dimension_error": mean_dimension,
            "mean_bounds_iou": mean_iou,
        },
        "thresholds": thresholds,
        "matches": match_records,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--truth-dir", type=Path, required=True)
    parser.add_argument("--observation-dir", type=Path, required=True)
    parser.add_argument("--candidate-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    report = evaluate_reconstruction(
        truth_dir=args.truth_dir,
        observation_dir=args.observation_dir,
        candidate_dir=args.candidate_dir,
    )
    encoded = json.dumps(report, indent=2, sort_keys=True) + "\n"
    if args.output:
        args.output.write_text(encoded, encoding="utf-8")
    print(encoded, end="")
    return 0 if report["status"] == "passed" else 2


if __name__ == "__main__":
    raise SystemExit(main())
