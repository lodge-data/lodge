import * as THREE from "three";

import type { SpatialCoverageProjection } from "./spatialCoverage";
import { disposeObject } from "./spatialThreeScene";

const TRACK_COLORS = ["#d946ef", "#f97316", "#84cc16", "#06b6d4"];

export function coverageObject(
  projection: SpatialCoverageProjection,
): THREE.Group {
  const group = new THREE.Group();
  group.name = `coverage:${projection.projection_hash}`;
  group.add(
    coveragePoints(
      projection.cells
        .filter((cell) => cell.state === "free")
        .map((cell) => cell.center_m),
      projection.resolution_m * 0.72,
      "#38bdf8",
      0.16,
    ),
  );
  projection.observer_tracks.forEach((track, index) => {
    if (track.samples.length < 2) return;
    const line = new THREE.Line(
      new THREE.BufferGeometry().setFromPoints(
        track.samples.map((sample) => new THREE.Vector3(...sample.position_m)),
      ),
      new THREE.LineBasicMaterial({
        color: TRACK_COLORS[index % TRACK_COLORS.length],
        transparent: true,
        opacity: 0.95,
        depthTest: false,
      }),
    );
    line.name = `observer-track:${track.observer_entity_id}:${track.source_operation_run_id}`;
    line.renderOrder = 6;
    group.add(line);
  });
  group.add(
    coverageInstances(
      projection.cells.filter((cell) => cell.state === "occupied"),
      projection.resolution_m,
      "#fb7185",
      0.76,
    ),
    coverageInstances(
      projection.cells.filter((cell) => cell.state === "uncertain"),
      projection.resolution_m,
      "#a78bfa",
      0.32,
    ),
    coveragePoints(
      projection.frontiers.map((frontier) => frontier.center_m),
      projection.resolution_m * 1.8,
      "#22d3ee",
      0.92,
    ),
  );
  group.traverse((object) => {
    object.raycast = () => undefined;
    if (object.renderOrder === 0) object.renderOrder = 4;
  });
  return group;
}

export function replaceCoverageObject(
  parent: THREE.Group,
  previous: THREE.Group | null,
  projection: SpatialCoverageProjection | null,
): THREE.Group | null {
  if (previous) {
    parent.remove(previous);
    disposeObject(previous);
  }
  if (!projection) return null;
  const next = coverageObject(projection);
  parent.add(next);
  return next;
}

function coveragePoints(
  centers: readonly [number, number, number][],
  size: number,
  color: string,
  opacity: number,
): THREE.Points {
  const positions = new Float32Array(centers.length * 3);
  centers.forEach((center, index) => positions.set(center, index * 3));
  const geometry = new THREE.BufferGeometry();
  geometry.setAttribute("position", new THREE.BufferAttribute(positions, 3));
  return new THREE.Points(
    geometry,
    new THREE.PointsMaterial({
      color,
      size,
      sizeAttenuation: true,
      transparent: true,
      opacity,
      depthWrite: false,
    }),
  );
}

function coverageInstances(
  cells: SpatialCoverageProjection["cells"],
  resolution: number,
  color: string,
  opacity: number,
): THREE.InstancedMesh {
  const size = resolution * 0.82;
  const mesh = new THREE.InstancedMesh(
    new THREE.BoxGeometry(size, size, size),
    new THREE.MeshBasicMaterial({
      color,
      transparent: true,
      opacity,
      depthWrite: false,
    }),
    cells.length,
  );
  const matrix = new THREE.Matrix4();
  cells.forEach((cell, index) => {
    matrix.makeTranslation(...cell.center_m);
    mesh.setMatrixAt(index, matrix);
  });
  mesh.instanceMatrix.needsUpdate = true;
  return mesh;
}
