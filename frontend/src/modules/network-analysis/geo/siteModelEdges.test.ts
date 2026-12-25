import type { GLTFPostprocessed } from "@loaders.gl/gltf";
import { describe, expect, it } from "vitest";

import { createSiteModelEdges } from "./siteModelEdges";

function squareModel(): GLTFPostprocessed {
  const position = {
    id: "position",
    components: 3,
    bytesPerComponent: 4,
    bytesPerElement: 12,
    value: new Float32Array([0, 0, 0, 1, 0, 0, 1, 1, 0, 0, 1, 0]),
    componentType: 5126,
    count: 4,
    type: "VEC3",
  };
  const indices = {
    id: "indices",
    components: 1,
    bytesPerComponent: 2,
    bytesPerElement: 2,
    value: new Uint16Array([0, 1, 2, 0, 2, 3]),
    componentType: 5123,
    count: 6,
    type: "SCALAR",
  };
  const mesh = {
    id: "mesh",
    primitives: [{ attributes: { POSITION: position }, indices }],
  };
  const node = { id: "node", mesh };
  const scene = { id: "scene", nodes: [node] };
  return {
    id: "model",
    extensionsUsed: [],
    extensionsRequired: [],
    accessors: [position, indices],
    animations: [],
    asset: { version: "2.0" },
    buffers: [],
    bufferViews: [],
    cameras: [],
    images: [],
    materials: [],
    meshes: [mesh],
    nodes: [node],
    samplers: [],
    scenes: [scene],
    scene,
    skins: [],
    textures: [],
  };
}

describe("createSiteModelEdges", () => {
  it("keeps the square outline and removes its coplanar diagonal", () => {
    const edges = createSiteModelEdges(squareModel());

    expect(edges).toHaveLength(4);
  });

  it("applies node transforms to extracted edges", () => {
    const model = squareModel();
    model.nodes[0].translation = [4, 7, 2];

    const edges = createSiteModelEdges(model);

    expect(Math.min(...edges.flatMap((edge) => [edge.sourcePosition[2], edge.targetPosition[2]])))
      .toBe(2);
  });
});
