// Two-dimensional default d3 link physics over packed endpoint indices.
// Adapted from d3-force-3d 3.0.6, src/link.js, under the MIT License:
// Copyright (c) 2017 Vasco Asturiano
//
// Permission is hereby granted, free of charge, to any person obtaining a copy
// of this software and associated documentation files (the "Software"), to deal
// in the Software without restriction, including without limitation the rights
// to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
// copies of the Software, and to permit persons to whom the Software is
// furnished to do so, subject to the following conditions:
//
// The above copyright notice and this permission notice shall be included in all
// copies or substantial portions of the Software.
//
// THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
// IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
// FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
// AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
// LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
// OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
// SOFTWARE.

import type { Force, SimulationNode } from "d3-force-3d";

/** Link rest length, d3's default. */
export const LINK_DISTANCE = 30;

/**
 * d3's link force without a link object per edge. At a million links the
 * object form costs more in allocation and id lookups than in physics.
 */
export function packedLinkForce(endpoints: Int32Array): Force {
  if (endpoints.length % 2) throw new Error("incomplete link endpoints");
  const linkCount = endpoints.length / 2;
  let nodes: SimulationNode[] = [];
  let random: () => number = Math.random;
  // Per-link constants, computed once in ``initialize`` as d3 does, not on
  // every tick.
  let strengths = new Float64Array(0);
  let biases = new Float64Array(0);

  const force: Force = (alpha: number) => {
    for (let i = 0; i < linkCount; i += 1) {
      const sourceId = endpoints[i * 2];
      const targetId = endpoints[i * 2 + 1];
      const source = nodes[sourceId];
      const target = nodes[targetId];
      let x =
        target.x + target.vx - source.x - source.vx || (random() - 0.5) * 1e-6;
      let y =
        target.y + target.vy - source.y - source.vy || (random() - 0.5) * 1e-6;
      const distance = Math.sqrt(x * x + y * y);
      const scale = ((distance - LINK_DISTANCE) / distance) * alpha * strengths[i];
      x *= scale;
      y *= scale;
      const bias = biases[i];
      target.vx -= x * bias;
      target.vy -= y * bias;
      source.vx += x * (1 - bias);
      source.vy += y * (1 - bias);
    }
  };
  force.initialize = (nextNodes, nextRandom, dimensions) => {
    if (dimensions !== 2) {
      throw new Error("packed link force requires two dimensions");
    }
    nodes = nextNodes;
    random = nextRandom;
    const degrees = new Float64Array(nodes.length);
    for (const endpoint of endpoints) {
      if (endpoint < 0 || endpoint >= nodes.length) {
        throw new Error("link endpoint outside graph");
      }
      degrees[endpoint] += 1;
    }
    strengths = new Float64Array(linkCount);
    biases = new Float64Array(linkCount);
    for (let i = 0; i < linkCount; i += 1) {
      const sourceDegree = degrees[endpoints[i * 2]];
      const targetDegree = degrees[endpoints[i * 2 + 1]];
      strengths[i] = 1 / Math.min(sourceDegree, targetDegree);
      biases[i] = sourceDegree / (sourceDegree + targetDegree);
    }
  };
  return force;
}
