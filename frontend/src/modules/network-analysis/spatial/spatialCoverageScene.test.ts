import { describe, expect, it, vi } from "vitest";
import * as THREE from "three";

import { coverageObject, replaceCoverageObject } from "./spatialCoverageScene";
import { disposeObject } from "./spatialThreeScene";
import type { SpatialCoverageProjection } from "./spatialCoverage";

const projection: SpatialCoverageProjection = {
  algorithm: "lodge.coverage-occupancy.v1",
  site_model_id: "model-1",
  frame_entity_id: "room-1",
  resolution_m: 0.1,
  source_evidence_hash: "a".repeat(64),
  projection_hash: "b".repeat(64),
  ray_count: 3,
  cell_update_count: 4,
  cell_count: 3,
  frontier_count: 1,
  cells: [
    cell("free", [0.05, 0.05, 0.05]),
    cell("occupied", [0.15, 0.05, 0.05]),
    cell("uncertain", [0.25, 0.05, 0.05]),
  ],
  frontiers: [
    {
      index: [0, 0, 0],
      center_m: [0.05, 0.05, 0.05],
      confidence: 0.6,
      unknown_face_count: 5,
    },
  ],
  observer_tracks: [
    {
      observer_entity_id: "robot-1",
      source_operation_run_id: "run-1",
      sample_count: 2,
      samples: [
        { observed_at: "2026-08-25T12:00:00Z", position_m: [0, 0, 0] },
        { observed_at: "2026-08-25T12:00:01Z", position_m: [1, 0, 0] },
      ],
    },
  ],
};

describe("coverageObject", () => {
  it("renders observed states and frontiers as non-pickable overlays", () => {
    const object = coverageObject(projection);
    const points = object.children.filter(
      (child): child is THREE.Points => child instanceof THREE.Points,
    );
    const instances = object.children.filter(
      (child): child is THREE.InstancedMesh =>
        child instanceof THREE.InstancedMesh,
    );

    expect(object.name).toBe(`coverage:${projection.projection_hash}`);
    expect(
      points.map((point) => point.geometry.getAttribute("position").count),
    ).toEqual([1, 1]);
    expect(instances.map((mesh) => mesh.count)).toEqual([1, 1]);
    expect(
      object.children.some((child) => child.name.startsWith("observer-track:")),
    ).toBe(true);
    expect(
      object.children.every(
        (child) => child.raycast({} as THREE.Raycaster, []) === undefined,
      ),
    ).toBe(true);
    disposeObject(object);
  });

  it("replaces only the coverage overlay and disposes its old GPU resources", () => {
    const world = new THREE.Group();
    const first = replaceCoverageObject(world, null, projection);
    const firstPoint = first?.children.find(
      (child): child is THREE.Points => child instanceof THREE.Points,
    );
    const dispose = vi.spyOn(firstPoint!.geometry, "dispose");

    const next = replaceCoverageObject(world, first, {
      ...projection,
      projection_hash: "c".repeat(64),
    });

    expect(dispose).toHaveBeenCalledOnce();
    expect(first?.parent).toBeNull();
    expect(world.children).toEqual([next]);
    replaceCoverageObject(world, next, null);
  });
});

function cell(
  state: SpatialCoverageProjection["cells"][number]["state"],
  center_m: [number, number, number],
): SpatialCoverageProjection["cells"][number] {
  return {
    index: [Math.round(center_m[0] * 10 - 0.5), 0, 0],
    center_m,
    state,
    occupancy_probability: state === "occupied" ? 0.8 : 0.2,
    confidence: 0.6,
    observation_count: 1,
    free_observation_count: state === "occupied" ? 0 : 1,
    occupied_observation_count: state === "occupied" ? 1 : 0,
    first_observed_at: "2026-08-25T12:00:00Z",
    last_observed_at: "2026-08-25T12:00:00Z",
  };
}
