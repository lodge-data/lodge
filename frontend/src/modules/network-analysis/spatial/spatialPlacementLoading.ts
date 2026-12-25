import * as THREE from "three";

import type { SpatialDisplayMode } from "./spatialCanvasTypes";
import {
  applyPlacement,
  boxObject,
  loadGlb,
  prepareMesh,
} from "./spatialThreeScene";
import {
  isSpatialPlacementProvisional,
  isSpatialPlacementVisible,
  type SpatialEntityPlacement,
} from "./spatialPlacements";
import { applyVisualNodeBindings } from "./spatialEmbeddedEntities";
import { batchStaticMeshes } from "./spatialMeshBatching";

const MAX_PARALLEL_GLB_LOADS = 4;

interface PlacementRecord {
  placement: SpatialEntityPlacement;
  baseline: boolean;
}

export interface LoadedSpatialPlacement {
  object: THREE.Object3D;
  placement: SpatialEntityPlacement;
  baseline: boolean;
}

function preparePlacementObject(
  object: THREE.Object3D,
  record: PlacementRecord,
  selectedEntityId: string | null,
  displayMode: SpatialDisplayMode,
): LoadedSpatialPlacement {
  const { baseline, placement } = record;
  applyPlacement(object, placement);
  if (placement.geometry.kind === "glb")
    applyVisualNodeBindings(object, placement.geometry.visual_node_bindings);
  // Batch after bindings are stamped: a bound node keeps geometry of its own so
  // picking still resolves it to its entity, everything else merges by material.
  batchStaticMeshes(object);
  prepareMesh(
    object,
    placement.entity_id,
    selectedEntityId === placement.entity_id,
    baseline ? "#64748b" : placement.color,
    isSpatialPlacementProvisional(placement),
  );
  if (baseline) {
    object.traverse((child) => {
      if (!(child instanceof THREE.Mesh)) return;
      const materials = Array.isArray(child.material)
        ? child.material
        : [child.material];
      materials.forEach((material) => {
        material.transparent = true;
        material.opacity = 0.22;
        material.depthWrite = false;
      });
    });
  }
  object.visible = isSpatialPlacementVisible(displayMode, placement);
  return { object, placement, baseline };
}

/**
 * Materialize governed placement geometry without making the first useful
 * frame wait on every binary asset. Boxes are emitted synchronously and GLBs
 * are fetched once per URL with bounded parallelism.
 */
export async function loadSpatialPlacementObjects({
  placements,
  baseline = [],
  selectedEntityId,
  displayMode,
  signal,
  fetchBytes,
  onObject,
}: {
  placements: readonly SpatialEntityPlacement[];
  baseline?: readonly SpatialEntityPlacement[];
  selectedEntityId: string | null;
  displayMode: SpatialDisplayMode;
  signal: AbortSignal;
  fetchBytes: (url: string, signal: AbortSignal) => Promise<ArrayBuffer>;
  onObject: (loaded: LoadedSpatialPlacement) => void;
}): Promise<void> {
  const records: PlacementRecord[] = [
    ...baseline.map((placement) => ({ placement, baseline: true })),
    ...placements.map((placement) => ({ placement, baseline: false })),
  ];

  records.forEach((record) => {
    if (record.placement.geometry.kind !== "box" || signal.aborted) return;
    onObject(
      preparePlacementObject(
        boxObject(record.placement),
        record,
        selectedEntityId,
        displayMode,
      ),
    );
  });

  const glbs = new Map<string, PlacementRecord[]>();
  records.forEach((record) => {
    if (record.placement.geometry.kind !== "glb") return;
    const grouped = glbs.get(record.placement.geometry.url) ?? [];
    grouped.push(record);
    glbs.set(record.placement.geometry.url, grouped);
  });
  const groups = [...glbs.entries()];
  let next = 0;
  const worker = async () => {
    while (!signal.aborted) {
      const index = next;
      next += 1;
      const group = groups[index];
      if (!group) return;
      const [url, groupedRecords] = group;
      const template = await loadGlb(await fetchBytes(url, signal));
      groupedRecords.forEach((record) => {
        if (signal.aborted) return;
        onObject(
          preparePlacementObject(
            template.clone(true),
            record,
            selectedEntityId,
            displayMode,
          ),
        );
      });
    }
  };
  await Promise.all(
    Array.from(
      { length: Math.min(MAX_PARALLEL_GLB_LOADS, groups.length) },
      worker,
    ),
  );
}
