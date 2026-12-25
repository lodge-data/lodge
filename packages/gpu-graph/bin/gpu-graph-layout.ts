#!/usr/bin/env node
/**
 * gpu-graph-layout: precompute a layout and write a .ggraph file.
 *
 *   gpu-graph-layout edges.csv -o graph.ggraph [--nodes nodes.csv]
 *   gpu-graph-layout --synthetic 1000000 -o graph.ggraph [--seed 1]
 *
 * edges.csv:  source,target            one edge per line, any string ids
 * nodes.csv:  id,label[,category]      optional labels and palette indices
 *
 * A header row is skipped when its first field is literally "source" (edges)
 * or "id" (nodes).
 */

import { createReadStream } from "node:fs";
import { writeFile } from "node:fs/promises";
import { createInterface } from "node:readline";
import { parseArgs } from "node:util";
import { encodeGraph } from "../src/format.ts";
import { layoutGraph } from "../src/layout/index.ts";
import { syntheticGraph } from "../src/synthetic.ts";

interface Prepared {
  nodeCount: number;
  edges: Uint32Array;
  labels: Array<string | null>;
  categories?: Uint16Array;
}

/** Minimal CSV field split: handles double-quoted fields with "" escapes. */
function splitCsvLine(line: string): string[] {
  const fields: string[] = [];
  let field = "";
  let quoted = false;
  for (let index = 0; index < line.length; index += 1) {
    const character = line[index];
    if (quoted) {
      if (character === '"' && line[index + 1] === '"') {
        field += '"';
        index += 1;
      } else if (character === '"') {
        quoted = false;
      } else {
        field += character;
      }
    } else if (character === '"') {
      quoted = true;
    } else if (character === ",") {
      fields.push(field);
      field = "";
    } else {
      field += character;
    }
  }
  fields.push(field);
  return fields.map((value) => value.trim());
}

async function* csvRows(path: string): AsyncGenerator<{ row: string[]; line: number }> {
  const lines = createInterface({ input: createReadStream(path), crlfDelay: Infinity });
  let line = 0;
  for await (const text of lines) {
    line += 1;
    if (text.trim().length === 0) continue;
    yield { row: splitCsvLine(text), line };
  }
}

async function prepareFromCsv(edgesPath: string, nodesPath?: string): Promise<Prepared> {
  const index = new Map<string, number>();
  const ids: string[] = [];
  const intern = (id: string) => {
    let value = index.get(id);
    if (value === undefined) {
      value = ids.length;
      index.set(id, value);
      ids.push(id);
    }
    return value;
  };
  const labels = new Map<number, string>();
  const categoryOf = new Map<number, number>();
  if (nodesPath) {
    for await (const { row, line } of csvRows(nodesPath)) {
      if (line === 1 && row[0] === "id") continue;
      if (row[0] === undefined || row[0] === "") {
        throw new Error(`${nodesPath}:${line}: missing node id`);
      }
      const node = intern(row[0]);
      if (row[1]) labels.set(node, row[1]);
      if (row[2] !== undefined && row[2] !== "") {
        const category = Number(row[2]);
        if (!Number.isInteger(category) || category < 0 || category > 65535) {
          throw new Error(`${nodesPath}:${line}: category must be an integer 0-65535`);
        }
        categoryOf.set(node, category);
      }
    }
  }
  // Grown by doubling, so a few million edges never sit in a number[].
  let edges = new Uint32Array(1 << 16);
  let edgeFill = 0;
  for await (const { row, line } of csvRows(edgesPath)) {
    if (line === 1 && row[0] === "source") continue;
    if (row.length < 2 || !row[0] || !row[1]) {
      throw new Error(`${edgesPath}:${line}: expected "source,target"`);
    }
    if (edgeFill + 2 > edges.length) {
      const grown = new Uint32Array(edges.length * 2);
      grown.set(edges);
      edges = grown;
    }
    edges[edgeFill] = intern(row[0]);
    edges[edgeFill + 1] = intern(row[1]);
    edgeFill += 2;
  }
  const nodeCount = ids.length;
  const categories = categoryOf.size > 0 ? new Uint16Array(nodeCount) : undefined;
  if (categories) for (const [node, category] of categoryOf) categories[node] = category;
  return {
    nodeCount,
    edges: edges.slice(0, edgeFill),
    labels: ids.map((id, node) => labels.get(node) ?? id),
    categories,
  };
}

const USAGE =
  "usage: gpu-graph-layout <edges.csv> -o <out.ggraph> [--nodes nodes.csv]\n" +
  "       gpu-graph-layout --synthetic <node count> -o <out.ggraph> [--seed n]\n" +
  "\n" +
  "  edges.csv   source,target per line, any string ids\n" +
  "  --nodes     optional id,label[,category] per line\n" +
  "  --synthetic generate a clustered test graph of this many nodes\n" +
  "  --seed      integer seed for --synthetic (default 1)\n" +
  "  -h, --help  print this help";

function usage(): never {
  console.error(USAGE);
  process.exit(2);
}

async function main(): Promise<void> {
  const { values, positionals } = parseArgs({
    allowPositionals: true,
    options: {
      out: { type: "string", short: "o" },
      nodes: { type: "string" },
      synthetic: { type: "string" },
      seed: { type: "string" },
      help: { type: "boolean", short: "h" },
    },
  });
  if (values.help) {
    console.log(USAGE);
    return;
  }
  if (!values.out) usage();
  let prepared: Prepared;
  if (values.synthetic) {
    const nodeCount = Number(values.synthetic);
    if (!Number.isInteger(nodeCount) || nodeCount <= 0) usage();
    const seed = Number(values.seed ?? 1);
    if (!Number.isInteger(seed)) usage();
    const graph = syntheticGraph({ nodeCount, seed });
    prepared = graph;
  } else {
    if (positionals.length !== 1) usage();
    prepared = await prepareFromCsv(positionals[0], values.nodes);
  }
  console.error(
    `gpu-graph-layout: ${prepared.nodeCount.toLocaleString()} nodes, ` +
      `${(prepared.edges.length / 2).toLocaleString()} edges`,
  );
  const result = layoutGraph(prepared.nodeCount, prepared.edges, {
    onProgress: ({ stage, nodes, seconds }) =>
      console.error(`  ${seconds.toFixed(1).padStart(7)}s  ${stage.padEnd(8)} ${nodes.toLocaleString()} nodes`),
  });
  const ids = new Uint32Array(prepared.nodeCount);
  for (let node = 0; node < prepared.nodeCount; node += 1) ids[node] = node;
  const bytes = encodeGraph({
    nodeCount: prepared.nodeCount,
    ids,
    positions: result.positions,
    lodRank: result.lodRank,
    categories: prepared.categories,
    labels: prepared.labels,
    edgeCount: prepared.edges.length / 2,
    edges: prepared.edges,
  });
  await writeFile(values.out, bytes);
  console.error(
    `gpu-graph-layout: ${result.componentCount.toLocaleString()} components, ` +
      `${result.levelCount} levels, ${result.seconds.toFixed(1)}s layout, ` +
      `wrote ${(bytes.byteLength / 1e6).toFixed(1)} MB to ${values.out}`,
  );
}

main().catch((error: unknown) => {
  console.error(`gpu-graph-layout: ${error instanceof Error ? error.message : String(error)}`);
  process.exit(1);
});
