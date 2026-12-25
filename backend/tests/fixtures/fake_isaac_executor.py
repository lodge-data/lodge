#!/usr/bin/env python3
"""Protocol fixture that behaves like one completed Isaac process."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPOSITORY_ROOT))

from integrations.isaac_sim.world_scene import materialize_world_scene  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--request", type=Path, required=True)
    parser.add_argument("--events", type=Path, required=True)
    parser.add_argument("--headless", action="store_true")
    args = parser.parse_args()
    request = json.loads(args.request.read_text(encoding="utf-8"))
    time.sleep(float((request.get("parameters") or {}).get("wait_seconds", 0)))
    scene = materialize_world_scene(args.request)
    entities_by_id = {entity["id"]: entity for entity in scene["entities"]}
    entities = [
        entities_by_id[entity_id] for members in scene["roles"].values() for entity_id in members
    ]
    if len(entities) < 2:
        raise ValueError("fixture requires at least two role entities")
    root_entity_id = scene["root_frame_entity_id"]
    started_at = datetime.now(timezone.utc)
    result = {
        "controller": "FakeFranka",
        "frames": 120,
        "world_scene": {
            "schema": scene["schema"],
            "entity_count": len(scene["entities"]),
            "relationship_count": len(scene["relationships"]),
            "site_model_source": scene["site_model"]["source_path"],
        },
    }
    input_artifacts = request.get("input_artifacts") or []
    if input_artifacts:
        verified_inputs = []
        for artifact in input_artifacts:
            path = (args.request.parent / artifact["path"]).resolve()
            if not path.is_relative_to(args.request.parent.resolve()) or not path.is_file():
                raise ValueError("fixture input artifact is unavailable")
            content = path.read_bytes()
            if len(content) != artifact["size_bytes"]:
                raise ValueError("fixture input artifact size mismatch")
            if hashlib.sha256(content).hexdigest() != artifact["sha256"]:
                raise ValueError("fixture input artifact hash mismatch")
            verified_inputs.append(artifact["name"])
        result["verified_input_artifacts"] = verified_inputs
    output = json.dumps(
        {
            "schema": "lodge.spatial-reconstruction.v1",
            "revision_name": "Fixture reconstruction",
            "entities": [
                {
                    "entity_id": (
                        "00000000-0000-0000-0000-000000000001"
                        if index == 0
                        and (request.get("parameters") or {}).get(
                            "invalid_reconstruction_entity_id"
                        )
                        else entity["id"]
                    ),
                    "name": entity["canonical_name"],
                    "position_m": entity["frame"]["position_m"],
                    "dimensions_m": entity["geometry"].get("dimensions_m", [0.1, 0.1, 0.1]),
                    "orientation_degrees": [0.0, 0.0, 0.0],
                    "confidence": 0.95,
                    "evidence": "fixture governed observation output",
                }
                for index, entity in enumerate(entities)
            ],
        },
        separators=(",", ":"),
    ).encode("utf-8")
    output_dir = args.request.parent / "outputs"
    output_dir.mkdir(mode=0o700)
    output_path = output_dir / "reconstruction.json"
    output_path.write_bytes(output)
    result["output_artifacts"] = [
        {
            "name": "reconstruction.json",
            "path": "outputs/reconstruction.json",
            "filename": "reconstruction.json",
            "content_type": "application/json",
            "size_bytes": len(output),
            "sha256": hashlib.sha256(output).hexdigest(),
        }
    ]
    observations = [
        {
            "kind": "observation",
            "observation": {
                "entity_id": entities[0]["id"],
                "frame_entity_id": root_entity_id,
                "position_m": [0.25, 0.0, 0.0],
                "orientation_quaternion_xyzw": [0.0, 0.0, 0.0, 1.0],
                "observed_at": started_at.isoformat(),
                "confidence": 1.0,
            },
        },
        {
            "kind": "observation",
            "observation": {
                "entity_id": entities[1]["id"],
                "frame_entity_id": root_entity_id,
                "position_m": [0.4, -0.2, 0.12],
                "orientation_quaternion_xyzw": [0.0, 0.0, 0.0, 1.0],
                "observed_at": (started_at + timedelta(milliseconds=1)).isoformat(),
                "confidence": 1.0,
            },
        },
        {
            "kind": "observation",
            "observation": {
                "observation_kind": "ambiguous",
                "detection_id": "fixture-track-ambiguous-1",
                "identity_candidates": [
                    {"entity_id": entities[0]["id"], "likelihood": 0.55},
                    {"entity_id": entities[1]["id"], "likelihood": 0.45},
                ],
                "frame_entity_id": root_entity_id,
                "position_m": [0.33, -0.1, 0.08],
                "orientation_quaternion_xyzw": [0.0, 0.0, 0.0, 1.0],
                "observed_at": (started_at + timedelta(milliseconds=2)).isoformat(),
                "confidence": 0.62,
            },
        },
        {
            "kind": "observation",
            "observation": {
                "observation_kind": "coverage",
                "frame_entity_id": root_entity_id,
                "observer_entity_id": entities[0]["id"],
                "origin_m": [0.0, 0.0, 0.5],
                "endpoint_m": [1.25, 0.0, 0.5],
                "terminal_kind": "occupied",
                "observed_at": (started_at + timedelta(milliseconds=3)).isoformat(),
                "confidence": 0.96,
            },
        },
    ]
    events = [
        {"kind": "progress", "stage": "physics", "detail": "Physics task started"},
        *([] if (request.get("parameters") or {}).get("suppress_observations") else observations),
        {
            "kind": "result",
            "detail": "Physics task completed",
            "result": result,
        },
    ]
    with args.events.open("a", encoding="utf-8") as output:
        for event in events:
            output.write(json.dumps(event, separators=(",", ":")) + "\n")
        output.flush()
    time.sleep(float((request.get("parameters") or {}).get("post_result_wait_seconds", 0)))


if __name__ == "__main__":
    main()
