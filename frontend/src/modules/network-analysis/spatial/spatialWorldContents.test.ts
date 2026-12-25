import { describe, expect, it, vi } from "vitest";
import * as THREE from "three";

import {
  clearSpatialWorldContents,
  populateSpatialWorld,
  type PopulateSpatialWorldOptions,
} from "./spatialWorldContents";
import type { SpatialEntityPlacement } from "./spatialPlacements";

function boxPlacement(id: string): SpatialEntityPlacement {
  return {
    id,
    entity_id: id,
    canonical_name: id,
    entity_type: "engineering_part",
    position: [0, 0, 0],
    orientation_degrees: [0, 0, 0],
    geometry: { kind: "box", dimensions_m: [1, 1, 1] },
    render_mode: "overlay_and_reconstruction",
    frame_path_entity_ids: [id],
    observed_at: null,
    confidence: 1,
    color: "#22c55e",
    icon: null,
    assurance: {
      status: "accepted",
      geometry_fidelity: "parametric_envelope",
      geometry_review_status: "accepted",
      placement_review_status: "accepted",
      placement_evidence: "source_located",
    },
  } as SpatialEntityPlacement;
}

function options(
  world: THREE.Group,
  placements: SpatialEntityPlacement[],
  facility: THREE.Object3D | null = null,
): PopulateSpatialWorldOptions {
  const camera = new THREE.PerspectiveCamera();
  return {
    world,
    camera,
    controls: {
      target: new THREE.Vector3(),
      update: () => {},
    } as unknown as PopulateSpatialWorldOptions["controls"],
    entityObjects: new Map<string, THREE.Object3D>(),
    facility,
    placements,
    comparison: null,
    displayMode: "overlay",
    selectedEntityId: null,
    dependencyLinks: [],
    trajectories: [],
    trajectoryGroups: [],
    restoredCamera: { position: [1, 1, 1], target: [0, 0, 0] },
    cameraWasChanged: () => false,
    signal: new AbortController().signal,
    fetchBytes: async () => new ArrayBuffer(0),
    invalidate: () => {},
    captureCamera: () => {},
    applyVisualState: () => {},
    attachTransform: () => {},
  };
}

describe("spatial world contents", () => {
  it("adds the placement set to the world and reports what it added", async () => {
    const world = new THREE.Group();

    const contents = await populateSpatialWorld(
      options(world, [boxPlacement("part-a"), boxPlacement("part-b")]),
    );

    expect(contents.objects).toHaveLength(2);
    contents.objects.forEach((object) => expect(object.parent).toBe(world));
  });

  it("removes exactly what it added, leaving the rest of the scene alone", async () => {
    const world = new THREE.Group();
    const facility = new THREE.Group();
    facility.name = "facility";
    world.add(facility);
    const opts = options(world, [boxPlacement("part-a")], facility);

    const contents = await populateSpatialWorld(opts);
    expect(world.children).toHaveLength(2);

    clearSpatialWorldContents(world, opts.entityObjects, contents);

    expect(world.children).toEqual([facility]);
    expect(contents.objects).toHaveLength(0);
  });

  it("disposes the geometry it removes so a rebuild does not leak", async () => {
    const world = new THREE.Group();
    const opts = options(world, [boxPlacement("part-a")]);
    const contents = await populateSpatialWorld(opts);
    // A provisional placement is a shell group, so the geometry sits below it.
    const geometries: THREE.BufferGeometry[] = [];
    contents.objects.forEach((object) =>
      object.traverse((child) => {
        if (child instanceof THREE.Mesh) geometries.push(child.geometry);
      }),
    );
    expect(geometries.length).toBeGreaterThan(0);
    const disposals = geometries.map((geometry) =>
      vi.spyOn(geometry, "dispose"),
    );

    clearSpatialWorldContents(world, opts.entityObjects, contents);

    disposals.forEach((dispose) => expect(dispose).toHaveBeenCalled());
  });

  it("gives back only its own entity ids, never the facility's", async () => {
    const world = new THREE.Group();
    const facility = new THREE.Group();
    const opts = options(world, [boxPlacement("part-a")], facility);
    // The renderer registers the facility once, outside any placement set.
    opts.entityObjects.set("facility-1", facility);

    const contents = await populateSpatialWorld(opts);
    expect(opts.entityObjects.get("part-a")).toBeDefined();
    expect(contents.entityIds).toEqual(["part-a"]);

    clearSpatialWorldContents(world, opts.entityObjects, contents);

    expect(opts.entityObjects.has("part-a")).toBe(false);
    expect(opts.entityObjects.get("facility-1")).toBe(facility);
  });

  it("swaps one placement set for the next without stale entries", async () => {
    const world = new THREE.Group();
    const opts = options(world, [boxPlacement("part-a")]);

    const first = await populateSpatialWorld(opts);
    clearSpatialWorldContents(world, opts.entityObjects, first);
    await populateSpatialWorld({ ...opts, placements: [boxPlacement("part-b")] });

    expect(opts.entityObjects.has("part-a")).toBe(false);
    expect(opts.entityObjects.has("part-b")).toBe(true);
    expect(world.children).toHaveLength(1);
  });

  it("does nothing when asked to clear contents that were never built", () => {
    const world = new THREE.Group();
    const facility = new THREE.Group();
    world.add(facility);

    expect(() => clearSpatialWorldContents(world, new Map(), null)).not.toThrow();
    expect(world.children).toEqual([facility]);
  });
});
