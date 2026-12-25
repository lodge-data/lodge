/**
 * Deterministic synthetic graphs shaped like real ones, for demos and
 * benchmarks.
 *
 * Uniform random graphs are the wrong test: every node has about the same
 * degree, nothing clusters, and a renderer that is slow on hubs or dense
 * clusters looks fine. Real graphs are communities of very uneven size, each
 * with a few hubs, joined by a thin layer of bridges. This builds that shape:
 * Zipf-sized communities, preferential attachment inside each, and a small
 * fraction of edges to nearby communities.
 */

export interface SyntheticGraph {
  nodeCount: number;
  edgeCount: number;
  /** Source and target node indices, two per edge. */
  edges: Uint32Array;
  /** Community per node, usable as a palette index. */
  categories: Uint16Array;
  labels: string[];
}

export interface SyntheticOptions {
  nodeCount: number;
  /** Edges added per node by preferential attachment. Default 2, which
   *  gives an average degree of about four. */
  edgesPerNode?: number;
  /** Fraction of edges that leave their community. Default 0.04. */
  bridgeFraction?: number;
  communities?: number;
  seed?: number;
}

/** mulberry32: a small, fast, seedable PRNG. */
function random32(seed: number): () => number {
  let state = seed >>> 0;
  return () => {
    state = (state + 0x6d2b79f5) >>> 0;
    let t = state;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

const SYLLABLES = [
  "ka", "lo", "mi", "ra", "ten", "vo", "sil", "dun", "ber", "an", "ix", "or",
  "pel", "qua", "ze", "nor", "tal", "fen", "gri", "hal",
];

function communityName(index: number): string {
  const a = SYLLABLES[index % SYLLABLES.length];
  const b = SYLLABLES[Math.floor(index / SYLLABLES.length) % SYLLABLES.length];
  const c = Math.floor(index / (SYLLABLES.length * SYLLABLES.length));
  const name = `${a}${b}`;
  return `${name.charAt(0).toUpperCase()}${name.slice(1)}${c > 0 ? c : ""}`;
}

export function syntheticGraph(options: SyntheticOptions): SyntheticGraph {
  const nodeCount = Math.max(0, Math.floor(options.nodeCount));
  const perNode = options.edgesPerNode ?? 2;
  const bridgeFraction = options.bridgeFraction ?? 0.04;
  const communityCount = Math.max(
    1,
    Math.min(nodeCount, options.communities ?? Math.round(Math.sqrt(nodeCount) / 2)),
  );
  const random = random32(options.seed ?? 1);

  // Zipf sizes, every community at least two nodes.
  const weights = Array.from({ length: communityCount }, (_, i) => 1 / (i + 1) ** 0.85);
  const weightSum = weights.reduce((sum, value) => sum + value, 0);
  const sizes = weights.map((w) => Math.max(2, Math.floor((w / weightSum) * nodeCount)));
  let assigned = sizes.reduce((sum, value) => sum + value, 0);
  for (let index = 0; assigned !== nodeCount; index = (index + 1) % communityCount) {
    if (assigned < nodeCount) {
      sizes[index] += 1;
      assigned += 1;
    } else if (sizes[index] > 2) {
      sizes[index] -= 1;
      assigned -= 1;
    }
  }
  const starts = new Uint32Array(communityCount + 1);
  for (let index = 0; index < communityCount; index += 1) {
    starts[index + 1] = starts[index] + sizes[index];
  }

  const categories = new Uint16Array(nodeCount);
  const labels = new Array<string>(nodeCount);
  const edgeList: number[] = [];
  for (let community = 0; community < communityCount; community += 1) {
    const start = starts[community];
    const end = starts[community + 1];
    const name = communityName(community);
    // Endpoint pool for preferential attachment: a node appears once per
    // incident edge, so sampling the pool samples by degree.
    const pool: number[] = [];
    for (let node = start; node < end; node += 1) {
      categories[node] = community % 65535;
      labels[node] = `${name} ${node - start + 1}`;
      if (node === start) continue;
      const links = Math.min(perNode, node - start);
      for (let link = 0; link < links; link += 1) {
        const target =
          pool.length === 0 || random() < 0.1
            ? start + Math.floor(random() * (node - start))
            : pool[Math.floor(random() * pool.length)];
        edgeList.push(node, target);
        pool.push(node, target);
      }
    }
  }
  // Bridges: most stay inside a neighbourhood of about twenty communities, a
  // few cross to anywhere. That gives clusters of clusters joined into one
  // world, which is how organizational and knowledge graphs actually look. A
  // bridge pattern along a line of communities would lay out as long strands.
  const neighbourhood = 20;
  const bridges = Math.round((edgeList.length / 2) * bridgeFraction);
  const communityOf = (node: number) => {
    let low = 0;
    let high = communityCount - 1;
    let found = 0;
    while (low <= high) {
      const mid = (low + high) >> 1;
      if (starts[mid] <= node) {
        found = mid;
        low = mid + 1;
      } else {
        high = mid - 1;
      }
    }
    return found;
  };
  for (let bridge = 0; bridge < bridges; bridge += 1) {
    const source = Math.floor(random() * nodeCount);
    const community = communityOf(source);
    let other: number;
    if (random() < 0.85) {
      const base = community - (community % neighbourhood);
      const span = Math.min(neighbourhood, communityCount - base);
      other = base + Math.floor(random() * span);
    } else {
      other = Math.floor(random() * communityCount);
    }
    const target = starts[other] + Math.floor(random() * sizes[other]);
    if (target !== source) edgeList.push(source, target);
  }
  return {
    nodeCount,
    edgeCount: edgeList.length / 2,
    edges: Uint32Array.from(edgeList),
    categories,
    labels,
  };
}
