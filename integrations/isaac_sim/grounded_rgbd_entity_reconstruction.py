#!/usr/bin/env python3
"""Create per-entity observed meshes from grounded masks and calibrated RGB-D."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import platform
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

try:
    from .rgbd_scene_glb import _capture_mesh, backproject_capture, write_scene_glb
except ImportError:
    from rgbd_scene_glb import _capture_mesh, backproject_capture, write_scene_glb

DEFAULT_DETECTOR = "IDEA-Research/grounding-dino-tiny"
DEFAULT_SEGMENTER = "facebook/sam2.1-hiera-small"


def _vector(value: object, *, label: str) -> np.ndarray:
    result = np.asarray(value, dtype=float)
    if result.shape != (3,) or not np.isfinite(result).all():
        raise ValueError(f"{label} must contain three finite numbers")
    return result


def _load_config(path: Path) -> list[dict[str, Any]]:
    document = json.loads(path.read_text(encoding="utf-8"))
    entities = document.get("entities")
    if not isinstance(entities, list) or not entities:
        raise ValueError("config must contain entities")
    normalized = []
    ids: set[str] = set()
    for raw in entities:
        if not isinstance(raw, dict):
            raise ValueError("each configured entity must be an object")
        entity_id = str(raw.get("id") or "").strip()
        prompt = str(raw.get("prompt") or "").strip()
        radius = float(raw.get("maximum_seed_distance_m", 2.0))
        support_clearance = float(raw.get("support_clearance_m", 0.0))
        if not entity_id or entity_id in ids or not prompt:
            raise ValueError("configured entities need unique ids and prompts")
        if not math.isfinite(radius) or radius <= 0:
            raise ValueError("maximum_seed_distance_m must be positive")
        if not math.isfinite(support_clearance) or support_clearance < 0:
            raise ValueError("support_clearance_m must be non-negative")
        ids.add(entity_id)
        normalized.append(
            {
                "id": entity_id,
                "prompt": prompt,
                "seed_m": _vector(raw.get("seed_m"), label=f"{entity_id}.seed_m"),
                "maximum_seed_distance_m": radius,
                "support_clearance_m": support_clearance,
            }
        )
    return normalized


def seed_ownership(
    points: np.ndarray,
    *,
    seeds_m: np.ndarray,
    seed_radii_m: np.ndarray,
    entity_index: int,
) -> np.ndarray:
    """Assign points by distance relative to each entity's calibrated extent."""

    if points.ndim != 3 or points.shape[2] != 3:
        raise ValueError("points must have shape (height, width, 3)")
    if seeds_m.ndim != 2 or seeds_m.shape[1] != 3:
        raise ValueError("seeds_m must have shape (entities, 3)")
    if seed_radii_m.shape != (len(seeds_m),) or (seed_radii_m <= 0).any():
        raise ValueError("seed_radii_m must contain one positive radius per entity")
    if entity_index < 0 or entity_index >= len(seeds_m):
        raise ValueError("entity_index is outside seeds_m")
    distances = np.linalg.norm(points[:, :, None, :] - seeds_m[None, None, :, :], axis=3)
    distances /= seed_radii_m[None, None, :]
    return np.argmin(distances, axis=2) == entity_index


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _box_world_distance(
    box: np.ndarray,
    *,
    points: np.ndarray,
    valid: np.ndarray,
    seed_m: np.ndarray,
) -> float:
    height, width = valid.shape
    x1, y1, x2, y2 = box
    left = max(0, min(width - 1, int(math.floor(x1))))
    right = max(left + 1, min(width, int(math.ceil(x2))))
    top = max(0, min(height - 1, int(math.floor(y1))))
    bottom = max(top + 1, min(height, int(math.ceil(y2))))
    region_valid = valid[top:bottom, left:right]
    if not region_valid.any():
        return math.inf
    region_points = points[top:bottom, left:right][region_valid]
    distances = np.linalg.norm(region_points - seed_m, axis=1)
    return float(np.percentile(distances, 5.0))


def select_detection(
    boxes: np.ndarray,
    scores: np.ndarray,
    *,
    points: np.ndarray,
    valid: np.ndarray,
    seed_m: np.ndarray,
    maximum_seed_distance_m: float,
) -> np.ndarray | None:
    """Pick the grounded box that actually contains observed points near the seed."""

    ranked = []
    for box, score in zip(boxes, scores, strict=True):
        distance = _box_world_distance(
            box,
            points=points,
            valid=valid,
            seed_m=seed_m,
        )
        if distance <= maximum_seed_distance_m:
            ranked.append((distance, -float(score), box))
    return min(ranked, key=lambda item: (item[0], item[1]))[2] if ranked else None


def reconstruct_entities(
    *,
    observation_dir: Path,
    config_path: Path,
    output_dir: Path,
    detector_model: str = DEFAULT_DETECTOR,
    segmenter_model: str = DEFAULT_SEGMENTER,
    stride: int = 2,
    maximum_edge_m: float = 0.08,
    detection_threshold: float = 0.15,
) -> dict[str, Any]:
    if stride < 1 or stride > 16:
        raise ValueError("stride must be between 1 and 16")
    entities = _load_config(config_path)
    packet = json.loads((observation_dir / "sensor_packet.json").read_text(encoding="utf-8"))
    captures = packet.get("captures")
    if not isinstance(captures, list) or not captures:
        raise ValueError("observation packet has no captures")

    import torch
    from transformers import (
        AutoModelForZeroShotObjectDetection,
        AutoProcessor,
        Sam2Model,
        Sam2Processor,
    )

    device = "cuda" if torch.cuda.is_available() else "cpu"
    detector_processor = AutoProcessor.from_pretrained(detector_model, local_files_only=True)
    detector = AutoModelForZeroShotObjectDetection.from_pretrained(
        detector_model, local_files_only=True
    ).to(device)
    segmenter_processor = Sam2Processor.from_pretrained(segmenter_model, local_files_only=True)
    segmenter = Sam2Model.from_pretrained(segmenter_model, local_files_only=True).to(device)
    detector.eval()
    segmenter.eval()

    meshes_by_entity: dict[str, list[tuple[np.ndarray, np.ndarray, np.ndarray]]] = {
        entity["id"]: [] for entity in entities
    }
    seeds_m = np.stack([entity["seed_m"] for entity in entities])
    seed_radii_m = np.asarray(
        [entity["maximum_seed_distance_m"] for entity in entities], dtype=float
    )
    evidence_by_entity: dict[str, list[dict[str, Any]]] = {entity["id"]: [] for entity in entities}
    for capture in captures:
        image = Image.open(observation_dir / capture["rgb_path"]).convert("RGB")
        rgb = np.asarray(image)
        depth = np.load(observation_dir / capture["depth_path"], allow_pickle=False)
        full_points, _full_colors, full_valid = backproject_capture(
            capture=capture,
            depth=depth,
            rgb=rgb,
            stride=1,
        )
        for entity_index, entity in enumerate(entities):
            detector_inputs = detector_processor(
                images=image,
                text=f"{entity['prompt']}.",
                return_tensors="pt",
            ).to(device)
            with torch.inference_mode():
                detector_output = detector(**detector_inputs)
            detections = detector_processor.post_process_grounded_object_detection(
                detector_output,
                detector_inputs.input_ids,
                threshold=detection_threshold,
                text_threshold=0.1,
                target_sizes=[image.size[::-1]],
            )[0]
            boxes = detections["boxes"].detach().cpu().numpy()
            scores = detections["scores"].detach().cpu().numpy()
            box = select_detection(
                boxes,
                scores,
                points=full_points,
                valid=full_valid,
                seed_m=entity["seed_m"],
                maximum_seed_distance_m=entity["maximum_seed_distance_m"],
            )
            if box is None:
                continue
            segmenter_inputs = segmenter_processor(
                images=image,
                input_boxes=[[box.tolist()]],
                return_tensors="pt",
            ).to(device)
            with torch.inference_mode():
                segmenter_output = segmenter(**segmenter_inputs, multimask_output=True)
            masks = segmenter_processor.post_process_masks(
                segmenter_output.pred_masks,
                segmenter_inputs["original_sizes"],
            )[0][0]
            mask_index = int(segmenter_output.iou_scores[0, 0].argmax().item())
            mask = masks[mask_index].detach().cpu().numpy().astype(bool)
            points, colors, valid = backproject_capture(
                capture=capture,
                depth=depth,
                rgb=rgb,
                stride=stride,
            )
            sampled_mask = mask[::stride, ::stride]
            within_seed = (
                np.linalg.norm(points - entity["seed_m"][None, None, :], axis=2)
                <= entity["maximum_seed_distance_m"]
            )
            entity_valid = (
                valid
                & sampled_mask
                & within_seed
                & seed_ownership(
                    points,
                    seeds_m=seeds_m,
                    seed_radii_m=seed_radii_m,
                    entity_index=entity_index,
                )
            )
            if entity_valid.any() and entity["support_clearance_m"] > 0:
                support_z = float(points[:, :, 2][entity_valid].min())
                entity_valid &= points[:, :, 2] > support_z + entity["support_clearance_m"]
            try:
                mesh = _capture_mesh(
                    points,
                    colors,
                    entity_valid,
                    maximum_edge_m=maximum_edge_m,
                )
            except ValueError:
                continue
            meshes_by_entity[entity["id"]].append(mesh)
            evidence_by_entity[entity["id"]].append(
                {
                    "camera_id": capture.get("camera_id"),
                    "box_xyxy": box.astype(float).round(2).tolist(),
                    "detector_score": float(scores[np.argmin(np.linalg.norm(boxes - box, axis=1))]),
                    "mask_iou_score": float(segmenter_output.iou_scores[0, 0, mask_index]),
                }
            )

    output_dir.mkdir(parents=True, exist_ok=True)
    results = []
    for entity in entities:
        meshes = meshes_by_entity[entity["id"]]
        if not meshes:
            raise ValueError(f"no observed surface reconstructed for {entity['id']}")
        output = output_dir / f"{entity['id']}.glb"
        write_scene_glb(output, meshes)
        vertices = np.concatenate([mesh[0] for mesh in meshes])
        results.append(
            {
                "id": entity["id"],
                "prompt": entity["prompt"],
                "geometry_file": output.name,
                "vertex_count": int(len(vertices)),
                "minimum_m": vertices.min(axis=0).astype(float).tolist(),
                "maximum_m": vertices.max(axis=0).astype(float).tolist(),
                "evidence": evidence_by_entity[entity["id"]],
            }
        )
    result = {
        "device": device,
        "entities": results,
        "provenance": {
            "config_sha256": _sha256(config_path),
            "detector_model": detector_model,
            "observation_manifest_sha256": _sha256(observation_dir / "observation_manifest.json"),
            "platform": platform.platform(),
            "python": platform.python_version(),
            "segmenter_model": segmenter_model,
            "torch": torch.__version__,
            "transformers": __import__("transformers").__version__,
            "gpu": torch.cuda.get_device_name(0) if torch.cuda.is_available() else None,
            "parameters": {
                "detection_threshold": detection_threshold,
                "maximum_edge_m": maximum_edge_m,
                "stride": stride,
            },
        },
    }
    (output_dir / "grounded_reconstruction.json").write_text(
        json.dumps(result, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--observation-dir", type=Path, required=True)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--detector-model", default=DEFAULT_DETECTOR)
    parser.add_argument("--segmenter-model", default=DEFAULT_SEGMENTER)
    parser.add_argument("--stride", type=int, default=2)
    parser.add_argument("--maximum-edge-m", type=float, default=0.08)
    parser.add_argument("--detection-threshold", type=float, default=0.15)
    args = parser.parse_args()
    result = reconstruct_entities(
        observation_dir=args.observation_dir,
        config_path=args.config,
        output_dir=args.output_dir,
        detector_model=args.detector_model,
        segmenter_model=args.segmenter_model,
        stride=args.stride,
        maximum_edge_m=args.maximum_edge_m,
        detection_threshold=args.detection_threshold,
    )
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = ["reconstruct_entities", "seed_ownership", "select_detection"]
