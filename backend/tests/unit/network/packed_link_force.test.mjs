import assert from "node:assert/strict";
import path from "node:path";
import test from "node:test";
import { pathToFileURL } from "node:url";
import { packedLinkForce } from "../../../core/network/projections/packed_link_force.mjs";

const root = process.env.LODGE_D3_FORCE_NODE_MODULES;
const d3 = await import(root
  ? pathToFileURL(path.join(root, "d3-force-3d/src/index.js")).href
  : "d3-force-3d");

function run(packed, seeds, endpoints, ticks) {
  const nodes = seeds.map(([x, y], index) => ({ index, x, y, vx: 0, vy: 0 }));
  const links = packed
    ? packedLinkForce(Int32Array.from(endpoints.flat()))
    : d3.forceLink(endpoints.map(([source, target]) => ({ source, target })));
  const simulation = d3.forceSimulation(nodes, 2)
    .force("link", links)
    .force("charge", d3.forceManyBody().distanceMax(100).theta(1.2))
    .force("center", d3.forceCenter())
    .stop().alpha(0.2).alphaDecay(0.08).alphaMin(0);
  simulation.tick(ticks);
  return nodes.map(({ x, y, vx, vy }) => [x, y, vx, vy]);
}

for (const coincident of [false, true]) {
  for (const ticks of [1, 20, 100]) {
    test(`matches pinned d3 physics: coincident=${coincident}, ticks=${ticks}`, () => {
      for (const count of [1, 2, 17, 100]) {
        const seeds = Array.from({ length: count }, (_, i) =>
          coincident ? [0, 0] : [Math.sin(i) * 15, Math.cos(i) * 15]);
        // Duplicated edges model weights; self-links count twice, like d3.
        const edges = Array.from({ length: count * 3 }, (_, i) =>
          [i % count, (i * 17 + 1) % count]);
        assert.deepEqual(run(true, seeds, edges, ticks), run(false, seeds, edges, ticks));
        assert.deepEqual(run(true, seeds, [], ticks), run(false, seeds, [], ticks));
      }
    });
  }
}

test("rejects malformed endpoints before simulation", () => {
  assert.throws(() => packedLinkForce(new Int32Array([0])), /incomplete/);
  for (const endpoint of [-1, 2, 0.5, NaN]) {
    const force = packedLinkForce(new Float64Array([0, endpoint]));
    assert.throws(() => force.initialize([{}, {}], Math.random, 2), /outside graph/);
  }
  assert.throws(() => packedLinkForce(new Int32Array()).initialize([], Math.random, 3), /two dimensions/);
});
