// Batched d3-force-3d runner for Lodge network graph projections.
//
// Reads one binary request from stdin describing N independent graphs and
// writes one binary response to stdout. Binary rather than JSON because the
// multilevel layout hands this process ~900k nodes and ~1.5M links per level:
// the equivalent JSON is ~98 MB of text that materializes 2.4M short-lived
// JS objects on top of the simulation's own node objects. See
// backend/core/network/projections/layout/force_payload.py for the layout of
// the bytes; the two files are one protocol and change together.
//
// d3-force-3d seeds its own LCG per simulation, so a given request always
// produces the same coordinates.

import path from "node:path";
import { pathToFileURL } from "node:url";
import { packedLinkForce } from "./packed_link_force.mjs";

const REQUEST_MAGIC = 0x4647444c; // "LDGF" little-endian
const RESPONSE_MAGIC = 0x5047444c; // "LDGP" little-endian
const PROTOCOL_VERSION = 1;
const HEADER_BYTES = 16;
const GRAPH_HEADER_BYTES = 48;

async function loadD3Force() {
  const moduleRoot = process.env.LODGE_D3_FORCE_NODE_MODULES;
  if (!moduleRoot) return import("d3-force-3d");
  const entry = path.join(moduleRoot, "d3-force-3d", "src", "index.js");
  return import(pathToFileURL(entry).href);
}

async function readStdin() {
  const chunks = [];
  for await (const chunk of process.stdin) chunks.push(chunk);
  const joined = Buffer.concat(chunks);
  // Reuse standalone storage; pooled buffers need a copy for aligned views.
  return joined.byteOffset === 0 && joined.byteLength === joined.buffer.byteLength
    ? joined.buffer
    : joined.buffer.slice(joined.byteOffset, joined.byteOffset + joined.byteLength);
}

function parseRequest(buffer) {
  const header = new DataView(buffer);
  if (buffer.byteLength < HEADER_BYTES) throw new Error("force request truncated");
  if (header.getUint32(0, true) !== REQUEST_MAGIC) throw new Error("force request magic mismatch");
  if (header.getUint32(4, true) !== PROTOCOL_VERSION) throw new Error("force request version");
  const graphCount = header.getUint32(8, true);

  const graphs = [];
  let payloadOffset = HEADER_BYTES + GRAPH_HEADER_BYTES * graphCount;
  for (let index = 0; index < graphCount; index += 1) {
    const base = HEADER_BYTES + GRAPH_HEADER_BYTES * index;
    const nodeCount = header.getUint32(base, true);
    const linkCount = header.getUint32(base + 4, true);
    const graph = {
      nodeCount,
      linkCount,
      iterations: header.getUint32(base + 8, true),
      alpha: header.getFloat64(base + 16, true),
      alphaDecay: header.getFloat64(base + 24, true),
      distanceMax: header.getFloat64(base + 32, true),
      theta: header.getFloat64(base + 40, true),
      seedsOffset: payloadOffset,
      linksOffset: payloadOffset + nodeCount * 16,
    };
    payloadOffset = graph.linksOffset + linkCount * 8;
    graphs.push(graph);
  }
  if (payloadOffset !== buffer.byteLength) throw new Error("force request length mismatch");
  return graphs;
}

function layoutGraph(d3, buffer, graph, out) {
  const seeds = new Float64Array(buffer, graph.seedsOffset, graph.nodeCount * 2);
  if (graph.nodeCount === 0) return;

  const nodes = new Array(graph.nodeCount);
  for (let index = 0; index < graph.nodeCount; index += 1) {
    nodes[index] = { index, x: seeds[index * 2], y: seeds[index * 2 + 1], vx: 0, vy: 0 };
  }
  if (graph.linkCount > 0 && graph.iterations > 0) {
    const linkIndices = new Int32Array(buffer, graph.linksOffset, graph.linkCount * 2);
    const charge = d3.forceManyBody();
    if (Number.isFinite(graph.distanceMax) && graph.distanceMax > 0) {
      charge.distanceMax(graph.distanceMax);
    }
    if (Number.isFinite(graph.theta) && graph.theta > 0) {
      charge.theta(graph.theta);
    }
    // Keep the renderer's link/charge/center order and default link physics.
    // Packed endpoints avoid a link object and identifier lookup per edge.
    const simulation = d3
      .forceSimulation(nodes, 2)
      .force("link", packedLinkForce(linkIndices))
      .force("charge", charge)
      .force("center", d3.forceCenter())
      .stop()
      .alpha(graph.alpha)
      .alphaDecay(graph.alphaDecay)
      .alphaMin(0);
    simulation.tick(graph.iterations);
  }
  for (let index = 0; index < graph.nodeCount; index += 1) {
    const node = nodes[index];
    out[index * 2] = Number.isFinite(node.x) ? node.x : 0;
    out[index * 2 + 1] = Number.isFinite(node.y) ? node.y : 0;
  }
}

const d3 = await loadD3Force();
const buffer = await readStdin();
const graphs = parseRequest(buffer);
const totalNodes = graphs.reduce((sum, graph) => sum + graph.nodeCount, 0);
// A bare ArrayBuffer, not Buffer.allocUnsafe: pooled buffers carry an
// arbitrary byteOffset and Float64Array views demand 8-byte alignment.
const responseBuffer = new ArrayBuffer(HEADER_BYTES + totalNodes * 16);
const responseHeader = new DataView(responseBuffer);
responseHeader.setUint32(0, RESPONSE_MAGIC, true);
responseHeader.setUint32(4, PROTOCOL_VERSION, true);
responseHeader.setUint32(8, graphs.length, true);
responseHeader.setUint32(12, 0, true);

let outOffset = HEADER_BYTES;
for (const graph of graphs) {
  layoutGraph(d3, buffer, graph, new Float64Array(responseBuffer, outOffset, graph.nodeCount * 2));
  outOffset += graph.nodeCount * 16;
}

process.stdout.write(Buffer.from(responseBuffer));
