import { Matrix4 } from "@math.gl/core";
import type {
  GLTFMeshPrimitivePostprocessed,
  GLTFNodePostprocessed,
  GLTFPostprocessed,
} from "@loaders.gl/gltf";

export interface SiteModelEdge {
  sourcePosition: [number, number, number];
  targetPosition: [number, number, number];
}

interface CandidateEdge extends SiteModelEdge {
  normals: [number, number, number][];
}

const CREASE_COSINE = Math.cos((24 * Math.PI) / 180);
const SURFACE_OFFSET = 1.0015;

function nodeMatrix(node: GLTFNodePostprocessed): Matrix4 {
  if (node.matrix) return new Matrix4(node.matrix);

  const matrix = new Matrix4();
  if (node.translation) matrix.translate(node.translation);
  if (node.rotation) {
    matrix.multiplyRight(new Matrix4().fromQuaternion(node.rotation));
  }
  if (node.scale) matrix.scale(node.scale);
  return matrix;
}

function triangles(
  primitive: GLTFMeshPrimitivePostprocessed,
): [number, number, number][] {
  const positionCount = primitive.attributes.POSITION?.count ?? 0;
  const indices = primitive.indices?.value;
  const vertexIndices = indices
    ? Array.from(indices, Number)
    : Array.from({ length: positionCount }, (_, index) => index);
  const result: [number, number, number][] = [];

  if (primitive.mode === 5) {
    for (let index = 2; index < vertexIndices.length; index += 1) {
      const triangle = [
        vertexIndices[index - 2],
        vertexIndices[index - 1],
        vertexIndices[index],
      ] as [number, number, number];
      result.push(index % 2 === 0 ? triangle : [triangle[1], triangle[0], triangle[2]]);
    }
    return result;
  }

  if (primitive.mode === 6) {
    for (let index = 2; index < vertexIndices.length; index += 1) {
      result.push([vertexIndices[0], vertexIndices[index - 1], vertexIndices[index]]);
    }
    return result;
  }

  if (primitive.mode !== undefined && primitive.mode !== 4) return result;
  for (let index = 0; index + 2 < vertexIndices.length; index += 3) {
    result.push([
      vertexIndices[index],
      vertexIndices[index + 1],
      vertexIndices[index + 2],
    ]);
  }
  return result;
}

function point(
  primitive: GLTFMeshPrimitivePostprocessed,
  index: number,
  transform: Matrix4,
): [number, number, number] {
  const positions = primitive.attributes.POSITION.value;
  const start = index * primitive.attributes.POSITION.components;
  const transformed = transform.transformAsPoint([
    Number(positions[start]),
    Number(positions[start + 1]),
    Number(positions[start + 2]),
  ]);
  return [transformed[0], transformed[1], transformed[2]];
}

function normal(
  first: [number, number, number],
  second: [number, number, number],
  third: [number, number, number],
): [number, number, number] | null {
  const ab = second.map((value, axis) => value - first[axis]);
  const ac = third.map((value, axis) => value - first[axis]);
  const cross: [number, number, number] = [
    ab[1] * ac[2] - ab[2] * ac[1],
    ab[2] * ac[0] - ab[0] * ac[2],
    ab[0] * ac[1] - ab[1] * ac[0],
  ];
  const length = Math.hypot(...cross);
  return length > 1e-9
    ? [cross[0] / length, cross[1] / length, cross[2] / length]
    : null;
}

function positionKey(position: [number, number, number]): string {
  return position.map((value) => value.toPrecision(9)).join(",");
}

function edgeKey(
  source: [number, number, number],
  target: [number, number, number],
): string {
  const sourceKey = positionKey(source);
  const targetKey = positionKey(target);
  return sourceKey < targetKey
    ? `${sourceKey}|${targetKey}`
    : `${targetKey}|${sourceKey}`;
}

function addPrimitiveEdges(
  candidates: Map<string, CandidateEdge>,
  primitive: GLTFMeshPrimitivePostprocessed,
  transform: Matrix4,
): void {
  if (!primitive.attributes.POSITION) return;

  for (const triangle of triangles(primitive)) {
    const points = triangle.map((index) => point(primitive, index, transform)) as [
      [number, number, number],
      [number, number, number],
      [number, number, number],
    ];
    const triangleNormal = normal(...points);
    if (!triangleNormal) continue;

    for (const [from, to] of [
      [0, 1],
      [1, 2],
      [2, 0],
    ] as const) {
      const sourcePosition = points[from];
      const targetPosition = points[to];
      const key = edgeKey(sourcePosition, targetPosition);
      const candidate = candidates.get(key);
      if (candidate) candidate.normals.push(triangleNormal);
      else {
        candidates.set(key, {
          sourcePosition,
          targetPosition,
          normals: [triangleNormal],
        });
      }
    }
  }
}

function visitNode(
  candidates: Map<string, CandidateEdge>,
  node: GLTFNodePostprocessed,
  parentTransform: Matrix4,
): void {
  const transform = parentTransform.clone().multiplyRight(nodeMatrix(node));
  node.mesh?.primitives.forEach((primitive) =>
    addPrimitiveEdges(candidates, primitive, transform),
  );
  node.children?.forEach((child) => visitNode(candidates, child, transform));
}

function isVisibleEdge(candidate: CandidateEdge): boolean {
  if (candidate.normals.length < 2) return true;
  for (let first = 0; first < candidate.normals.length - 1; first += 1) {
    for (let second = first + 1; second < candidate.normals.length; second += 1) {
      const dot = candidate.normals[first].reduce(
        (sum, value, axis) => sum + value * candidate.normals[second][axis],
        0,
      );
      if (dot < CREASE_COSINE) return true;
    }
  }
  return false;
}

/** Extracts model boundaries and creases without drawing triangulation diagonals. */
export function createSiteModelEdges(model: GLTFPostprocessed): SiteModelEdge[] {
  const candidates = new Map<string, CandidateEdge>();
  const roots = model.scene?.nodes ?? model.scenes[0]?.nodes ?? [];
  roots.forEach((node) => visitNode(candidates, node, new Matrix4()));

  const visible = Array.from(candidates.values()).filter(isVisibleEdge);
  if (visible.length === 0) return [];
  const coordinates = visible.flatMap((edge) => [
    edge.sourcePosition,
    edge.targetPosition,
  ]);
  const center: [number, number, number] = [0, 1, 2].map(
    (axis) =>
      coordinates.reduce((sum, position) => sum + position[axis], 0) /
      coordinates.length,
  ) as [number, number, number];
  const offset = (position: [number, number, number]) =>
    position.map(
      (value, axis) => center[axis] + (value - center[axis]) * SURFACE_OFFSET,
    ) as [number, number, number];

  return visible.map((edge) => ({
    sourcePosition: offset(edge.sourcePosition),
    targetPosition: offset(edge.targetPosition),
  }));
}
