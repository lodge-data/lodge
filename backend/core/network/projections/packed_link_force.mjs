// Two-dimensional default d3 link physics over the request's packed endpoints.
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

export function packedLinkForce(endpoints) {
  if (endpoints.length % 2) throw new Error("incomplete link endpoints");
  const linkCount = endpoints.length / 2;
  let nodes, random, degrees;

  function force(alpha) {
    for (let i = 0; i < linkCount; i += 1) {
      const sourceId = endpoints[i * 2];
      const targetId = endpoints[i * 2 + 1];
      const source = nodes[sourceId];
      const target = nodes[targetId];
      let x = target.x + target.vx - source.x - source.vx || (random() - 0.5) * 1e-6;
      let y = target.y + target.vy - source.y - source.vy || (random() - 0.5) * 1e-6;
      const distance = Math.sqrt(x * x + y * y);
      const strength = 1 / Math.min(degrees[sourceId], degrees[targetId]);
      const scale = (distance - 30) / distance * alpha * strength;
      x *= scale;
      y *= scale;
      const bias = degrees[sourceId] / (degrees[sourceId] + degrees[targetId]);
      target.vx -= x * bias;
      target.vy -= y * bias;
      source.vx += x * (1 - bias);
      source.vy += y * (1 - bias);
    }
  }

  force.initialize = (nextNodes, nextRandom, dimensions) => {
    if (dimensions !== 2) throw new Error("packed link force requires two dimensions");
    nodes = nextNodes;
    random = nextRandom;
    degrees = new Float64Array(nodes.length);
    for (const endpoint of endpoints) {
      if (!Number.isInteger(endpoint) || endpoint < 0 || endpoint >= nodes.length) {
        throw new Error("link endpoint outside graph");
      }
      degrees[endpoint] += 1;
    }
  };
  return force;
}
