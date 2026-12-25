/**
 * Edge-list preparation shared by every layout stage.
 */

/** Unique undirected pairs (``low``, ``high``) and how many input edges each
 *  stands for. */
export interface WeightedPairs {
  pairs: Uint32Array;
  weights: Float64Array;
}

/**
 * Fold endpoint pairs into unique undirected pairs (``low``, ``high``), sorted
 * by ``low`` then ``high``, summing the weight of duplicates.
 *
 * Two stable counting sorts (by ``high``, then by ``low``) put duplicates next
 * to each other without a comparator or a hash map, in O(pairs + nodes).
 * Stability keeps duplicates in input order, so their weights are summed in
 * the same order every run and the layout stays deterministic.
 */
function foldPairs(
  nodeCount: number,
  lows: Uint32Array,
  highs: Uint32Array,
  weights: Float64Array | null,
): WeightedPairs {
  const count = lows.length;
  const byHigh = stableOrderBy(highs, nodeCount, null);
  const order = stableOrderBy(lows, nodeCount, byHigh);
  let unique = 0;
  for (let index = 0; index < count; index += 1) {
    const at = order[index];
    if (index === 0 || lows[at] !== lows[order[index - 1]] || highs[at] !== highs[order[index - 1]]) {
      unique += 1;
    }
  }
  const pairs = new Uint32Array(unique * 2);
  const summed = new Float64Array(unique);
  let slot = -1;
  for (let index = 0; index < count; index += 1) {
    const at = order[index];
    if (index === 0 || lows[at] !== lows[order[index - 1]] || highs[at] !== highs[order[index - 1]]) {
      slot += 1;
      pairs[slot * 2] = lows[at];
      pairs[slot * 2 + 1] = highs[at];
    }
    summed[slot] += weights ? weights[at] : 1;
  }
  return { pairs, weights: summed };
}

/** Positions of ``keys`` (each below ``range``) in stable ascending order,
 *  visiting them in ``within`` order when given (one radix pass). */
function stableOrderBy(
  keys: Uint32Array,
  range: number,
  within: Uint32Array | null,
): Uint32Array {
  const starts = new Uint32Array(range + 1);
  for (let index = 0; index < keys.length; index += 1) starts[keys[index] + 1] += 1;
  for (let key = 0; key < range; key += 1) starts[key + 1] += starts[key];
  const order = new Uint32Array(keys.length);
  for (let index = 0; index < keys.length; index += 1) {
    const at = within ? within[index] : index;
    order[starts[keys[at]]++] = at;
  }
  return order;
}

/**
 * Fold a directed edge list into unique undirected pairs with weights.
 *
 * Self-loops carry no layout information and multi-edges are one stronger
 * edge, so both collapse here once instead of in every level.
 */
export function canonicalEdges(
  nodeCount: number,
  edges: Uint32Array,
): WeightedPairs {
  const edgeCount = edges.length / 2;
  const lows = new Uint32Array(edgeCount);
  const highs = new Uint32Array(edgeCount);
  let kept = 0;
  for (let edge = 0; edge < edgeCount; edge += 1) {
    const a = edges[edge * 2];
    const b = edges[edge * 2 + 1];
    if (a === b) continue;
    if (a >= nodeCount || b >= nodeCount) {
      throw new RangeError(`edge ${edge} names a node outside ${nodeCount}`);
    }
    lows[kept] = a < b ? a : b;
    highs[kept] = a < b ? b : a;
    kept += 1;
  }
  return foldPairs(nodeCount, lows.subarray(0, kept), highs.subarray(0, kept), null);
}

/** Project pairs through ``mapping`` onto ``coarseCount`` nodes, dropping
 *  pairs that land inside one coarse node and summing the rest. */
export function contractPairs(
  { pairs, weights }: WeightedPairs,
  mapping: Uint32Array,
  coarseCount: number,
): WeightedPairs {
  const count = weights.length;
  const lows = new Uint32Array(count);
  const highs = new Uint32Array(count);
  const kept = new Float64Array(count);
  let fill = 0;
  for (let pair = 0; pair < count; pair += 1) {
    const a = mapping[pairs[pair * 2]];
    const b = mapping[pairs[pair * 2 + 1]];
    if (a === b) continue;
    lows[fill] = a < b ? a : b;
    highs[fill] = a < b ? b : a;
    kept[fill] = weights[pair];
    fill += 1;
  }
  return foldPairs(
    coarseCount,
    lows.subarray(0, fill),
    highs.subarray(0, fill),
    kept.subarray(0, fill),
  );
}

/** Disjoint-set forest with path halving, over ``Int32Array`` parents. */
export class UnionFind {
  readonly parent: Int32Array;

  constructor(size: number) {
    this.parent = new Int32Array(size);
    for (let index = 0; index < size; index += 1) this.parent[index] = index;
  }

  find(node: number): number {
    let current = node;
    while (this.parent[current] !== current) {
      this.parent[current] = this.parent[this.parent[current]];
      current = this.parent[current];
    }
    return current;
  }

  union(a: number, b: number): void {
    const rootA = this.find(a);
    const rootB = this.find(b);
    if (rootA === rootB) return;
    // Keep the lower index as root so labels are a pure function of input.
    if (rootA < rootB) this.parent[rootB] = rootA;
    else this.parent[rootA] = rootB;
  }

  /** A dense label per element, numbered in order of each set's lowest
   *  member, so labels are a pure function of the unions made. */
  denseLabels(): { labels: Uint32Array; count: number } {
    const size = this.parent.length;
    const labelOfRoot = new Int32Array(size).fill(-1);
    const labels = new Uint32Array(size);
    let count = 0;
    for (let node = 0; node < size; node += 1) {
      const root = this.find(node);
      if (labelOfRoot[root] < 0) {
        labelOfRoot[root] = count;
        count += 1;
      }
      labels[node] = labelOfRoot[root];
    }
    return { labels, count };
  }
}

/** One connected component in its own dense ``0..size-1`` index space. */
export interface Component {
  /** Global node index per local index, ascending. */
  nodes: Uint32Array;
  pairs: Uint32Array;
  weights: Float64Array;
}

/** Split into components ordered largest first, ties by lowest node index.
 *
 * Every component is a set of views over three arrays grouped by component,
 * so a graph of many isolated nodes costs no allocation per component. */
export function splitComponents(
  nodeCount: number,
  { pairs, weights }: WeightedPairs,
): Component[] {
  const forest = new UnionFind(nodeCount);
  const pairCount = pairs.length / 2;
  for (let pair = 0; pair < pairCount; pair += 1) {
    forest.union(pairs[pair * 2], pairs[pair * 2 + 1]);
  }
  // Labels follow each component's lowest member, so a lower label is the
  // lower-index tie-break.
  const { labels, count } = forest.denseLabels();
  const nodeStart = new Uint32Array(count + 1);
  const pairStart = new Uint32Array(count + 1);
  for (let node = 0; node < nodeCount; node += 1) nodeStart[labels[node] + 1] += 1;
  for (let pair = 0; pair < pairCount; pair += 1) pairStart[labels[pairs[pair * 2]] + 1] += 1;
  for (let label = 0; label < count; label += 1) {
    nodeStart[label + 1] += nodeStart[label];
    pairStart[label + 1] += pairStart[label];
  }
  // Nodes are visited ascending, so each component's nodes are ascending and
  // a node's local index is its position within its component.
  const groupedNodes = new Uint32Array(nodeCount);
  const localIndex = new Uint32Array(nodeCount);
  const nodeCursor = nodeStart.slice(0, count);
  for (let node = 0; node < nodeCount; node += 1) {
    const label = labels[node];
    localIndex[node] = nodeCursor[label] - nodeStart[label];
    groupedNodes[nodeCursor[label]++] = node;
  }
  const groupedPairs = new Uint32Array(pairCount * 2);
  const groupedWeights = new Float64Array(pairCount);
  const pairCursor = pairStart.slice(0, count);
  for (let pair = 0; pair < pairCount; pair += 1) {
    const a = pairs[pair * 2];
    const slot = pairCursor[labels[a]]++;
    groupedPairs[slot * 2] = localIndex[a];
    groupedPairs[slot * 2 + 1] = localIndex[pairs[pair * 2 + 1]];
    groupedWeights[slot] = weights[pair];
  }
  const order = Array.from({ length: count }, (_, label) => label);
  const sizeOf = (label: number) => nodeStart[label + 1] - nodeStart[label];
  order.sort((a, b) => sizeOf(b) - sizeOf(a) || a - b);
  return order.map((label) => ({
    nodes: groupedNodes.subarray(nodeStart[label], nodeStart[label + 1]),
    pairs: groupedPairs.subarray(pairStart[label] * 2, pairStart[label + 1] * 2),
    weights: groupedWeights.subarray(pairStart[label], pairStart[label + 1]),
  }));
}
