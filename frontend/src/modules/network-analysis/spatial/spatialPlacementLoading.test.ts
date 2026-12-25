import { describe, expect, it, vi } from "vitest";

import type { SpatialEntityPlacement } from "./spatialPlacements";
import { loadSpatialPlacementObjects } from "./spatialPlacementLoading";

function emptySceneGlb(): ArrayBuffer {
  const source = JSON.stringify({
    asset: { version: "2.0" },
    scene: 0,
    scenes: [{ nodes: [0] }],
    nodes: [{ name: "Part" }],
  });
  const padded = source.padEnd(Math.ceil(source.length / 4) * 4, " ");
  const bytes = new ArrayBuffer(20 + padded.length);
  const view = new DataView(bytes);
  view.setUint32(0, 0x46546c67, true);
  view.setUint32(4, 2, true);
  view.setUint32(8, bytes.byteLength, true);
  view.setUint32(12, padded.length, true);
  view.setUint32(16, 0x4e4f534a, true);
  new Uint8Array(bytes, 20).set(new TextEncoder().encode(padded));
  return bytes;
}

function placement(
  entityId: string,
  geometry: SpatialEntityPlacement["geometry"],
  renderMode: SpatialEntityPlacement["render_mode"] = "overlay_and_reconstruction",
): SpatialEntityPlacement {
  return {
    id: `placement-${entityId}`,
    entity_id: entityId,
    canonical_name: entityId,
    entity_type: "engineering_part",
    position: [0, 0, 0],
    orientation_degrees: [0, 0, 0],
    geometry,
    render_mode: renderMode,
    frame_path_entity_ids: [],
    observed_at: null,
    confidence: 1,
    assurance: {
      status: "accepted",
      geometry_fidelity:
        geometry.kind === "glb" ? "source_geometry" : "parametric_envelope",
      geometry_review_status: "accepted",
      placement_review_status: "accepted",
      placement_evidence: "source_located",
    },
    color: null,
    icon: null,
  };
}

describe("loadSpatialPlacementObjects", () => {
  it("emits boxes before binary geometry resolves and deduplicates GLB fetches", async () => {
    let resolveBytes: ((bytes: ArrayBuffer) => void) | undefined;
    const fetchBytes = vi.fn((url: string, signal: AbortSignal) => {
      void url;
      void signal;
      return new Promise<ArrayBuffer>((resolve) => {
        resolveBytes = resolve;
      });
    });
    const seen: string[] = [];
    const loading = loadSpatialPlacementObjects({
      placements: [
        placement("motor-left", {
          kind: "glb",
          url: "/assets/motor.glb",
          visual_node_bindings: [],
          source_file_id: "file-1",
        }),
        placement("payload", { kind: "box", dimensions_m: [1, 1, 1] }),
        placement("motor-right", {
          kind: "glb",
          url: "/assets/motor.glb",
          visual_node_bindings: [],
          source_file_id: "file-1",
        }),
      ],
      selectedEntityId: null,
      displayMode: "reconstruction",
      signal: new AbortController().signal,
      fetchBytes: (url, signal) => fetchBytes(url, signal),
      onObject: ({ placement: item }) => seen.push(item.entity_id),
    });

    expect(seen).toEqual(["payload"]);
    expect(fetchBytes).toHaveBeenCalledTimes(1);
    resolveBytes?.(emptySceneGlb());
    await loading;
    expect(seen).toEqual(["payload", "motor-left", "motor-right"]);
  });

  it("keeps reconstruction-only parts hidden in overlay mode", async () => {
    const visible: boolean[] = [];
    await loadSpatialPlacementObjects({
      placements: [
        placement(
          "chassis",
          { kind: "box", dimensions_m: [1, 1, 1] },
          "reconstruction_only",
        ),
      ],
      selectedEntityId: null,
      displayMode: "overlay",
      signal: new AbortController().signal,
      fetchBytes: vi.fn(),
      onObject: ({ object }) => visible.push(object.visible),
    });

    expect(visible).toEqual([false]);
  });

  it("styles baseline GLB meshes without treating scene groups as materials", async () => {
    const loaded: boolean[] = [];
    await loadSpatialPlacementObjects({
      placements: [],
      baseline: [
        placement("baseline-chassis", {
          kind: "glb",
          url: "/assets/chassis.glb",
          visual_node_bindings: [],
          source_file_id: "file-1",
        }),
      ],
      selectedEntityId: null,
      displayMode: "reconstruction",
      signal: new AbortController().signal,
      fetchBytes: async () => emptySceneGlb(),
      onObject: ({ baseline }) => loaded.push(baseline),
    });

    expect(loaded).toEqual([true]);
  });

  it("stops cloning a repeated GLB group after cancellation", async () => {
    const controller = new AbortController();
    const seen: string[] = [];
    await loadSpatialPlacementObjects({
      placements: [
        placement("wheel-front", {
          kind: "glb",
          url: "/assets/wheel.glb",
          visual_node_bindings: [],
          source_file_id: "file-1",
        }),
        placement("wheel-rear", {
          kind: "glb",
          url: "/assets/wheel.glb",
          visual_node_bindings: [],
          source_file_id: "file-1",
        }),
      ],
      selectedEntityId: null,
      displayMode: "reconstruction",
      signal: controller.signal,
      fetchBytes: async () => emptySceneGlb(),
      onObject: ({ placement: item }) => {
        seen.push(item.entity_id);
        controller.abort();
      },
    });

    expect(seen).toEqual(["wheel-front"]);
  });
});
