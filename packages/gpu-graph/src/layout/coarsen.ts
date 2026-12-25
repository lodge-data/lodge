/**
 * Contract a graph into a hierarchy of ever-smaller graphs.
 *
 * Flat force-directed layout cannot converge a million-node graph: global
 * structure travels one link per iteration. Coarsening solves the structure on
 * a couple of thousand supernodes and then interpolates back down, which is
 * where the speedup comes from.
 *
 * Matching is mutual-heaviest-neighbour (contract the strongest edge both ends
 * agree on), with a rescue for the nodes that pass strands: the leaves of a
 * hub all propose to the hub, which can accept only one, so the leftover
 * siblings are paired with each other instead. Every step is index-ordered, so
 * the hierarchy is a pure function of the edge list.
 */

import { contractPairs, UnionFind } from "./graph.ts";

export interface CoarseLevel {
  /** Fine node index to coarse node index. */
  mapping: Uint32Array;
  fineNodeCount: number;
  finePairs: Uint32Array;
  fineWeights: Float64Array;
  coarseNodeCount: number;
}

export interface Hierarchy {
  coarsestNodeCount: number;
  coarsestPairs: Uint32Array;
  coarsestWeights: Float64Array;
  /** Finest first. */
  levels: CoarseLevel[];
}

export interface HierarchyOptions {
  coarsestNodeLimit: number;
  maxLevels: number;
  matchingRounds: number;
  /** A rung must shrink to at most this fraction, or the rescue runs. */
  minShrinkRatio: number;
}

/** Separates exact ties in the matching score without reordering real
 *  weight differences. */
const TIE_JITTER = 1e-3;

/** A deterministic value in [0, 1) per undirected pair. */
function pairHash(a: number, b: number): number {
  let h = Math.imul(a ^ 0x9e3779b9, 0x85ebca6b) ^ Math.imul(b, 0xc2b2ae35);
  h ^= h >>> 16;
  h = Math.imul(h, 0x7feb352d);
  h ^= h >>> 15;
  h = Math.imul(h, 0x846ca68b);
  h ^= h >>> 16;
  return (h >>> 0) / 4294967296;
}

/**
 * Prefer heavy edges between light supernodes, as sfdp does. Raw weight alone
 * makes one supernode everyone's best partner: it is matched once and rejects
 * the rest, and matching stalls.
 */
function matchScores(
  pairs: Uint32Array,
  weights: Float64Array,
  sizes: Float64Array,
): Float64Array {
  const count = weights.length;
  const scores = new Float64Array(count);
  for (let pair = 0; pair < count; pair += 1) {
    const a = pairs[pair * 2];
    const b = pairs[pair * 2 + 1];
    const mass = Math.max(1, sizes[a] * sizes[b]);
    scores[pair] = (weights[pair] / mass) * (1 + TIE_JITTER * pairHash(a, b));
  }
  return scores;
}

/** Each node's highest-scoring neighbour among ``active`` pairs, or -1. */
function bestNeighbour(
  nodeCount: number,
  pairs: Uint32Array,
  scores: Float64Array,
  active: Uint8Array | null,
): Int32Array {
  const best = new Int32Array(nodeCount).fill(-1);
  const bestScore = new Float64Array(nodeCount).fill(-1);
  for (let pair = 0; pair < scores.length; pair += 1) {
    if (active && !active[pair]) continue;
    const a = pairs[pair * 2];
    const b = pairs[pair * 2 + 1];
    const score = scores[pair];
    if (score > bestScore[a] || (score === bestScore[a] && b < best[a])) {
      bestScore[a] = score;
      best[a] = b;
    }
    if (score > bestScore[b] || (score === bestScore[b] && a < best[b])) {
      bestScore[b] = score;
      best[b] = a;
    }
  }
  return best;
}

function mutualMatching(
  nodeCount: number,
  pairs: Uint32Array,
  scores: Float64Array,
  rounds: number,
): Int32Array {
  const partner = new Int32Array(nodeCount).fill(-1);
  const active = new Uint8Array(scores.length).fill(1);
  for (let round = 0; round < Math.max(1, rounds); round += 1) {
    const best = bestNeighbour(nodeCount, pairs, scores, active);
    let matched = 0;
    for (let node = 0; node < nodeCount; node += 1) {
      const other = best[node];
      if (other > node && best[other] === node) {
        partner[node] = other;
        partner[other] = node;
        matched += 1;
      }
    }
    if (matched === 0) break;
    let open = 0;
    for (let pair = 0; pair < scores.length; pair += 1) {
      if (!active[pair]) continue;
      if (partner[pairs[pair * 2]] >= 0 || partner[pairs[pair * 2 + 1]] >= 0) {
        active[pair] = 0;
      } else {
        open += 1;
      }
    }
    if (open === 0) break;
  }
  return partner;
}

/** Dense coarse ids for the merges, ordered by each group's lowest member. */
function groupLabels(
  nodeCount: number,
  merges: number[],
): { mapping: Uint32Array; count: number } {
  const forest = new UnionFind(nodeCount);
  for (let index = 0; index < merges.length; index += 2) {
    forest.union(merges[index], merges[index + 1]);
  }
  const { labels, count } = forest.denseLabels();
  return { mapping: labels, count };
}

/**
 * Pair stranded nodes that propose into the same group with each other. Only
 * an odd sibling with nobody left goes to its host, at most one per group, so
 * a hub cannot swallow its whole neighbourhood in one rung.
 */
function strandedMerges(
  stranded: number[],
  best: Int32Array,
  mapping: Uint32Array,
): number[] {
  const order = stranded.slice();
  order.sort(
    (a, b) => mapping[best[a]] - mapping[best[b]] || a - b,
  );
  const merges: number[] = [];
  let start = 0;
  while (start < order.length) {
    const group = mapping[best[order[start]]];
    let stop = start;
    while (stop < order.length && mapping[best[order[stop]]] === group) stop += 1;
    let index = start;
    for (; index + 1 < stop; index += 2) merges.push(order[index], order[index + 1]);
    if (index < stop) merges.push(order[index], best[order[index]]);
    start = stop;
  }
  return merges;
}

export function matchLevel(
  nodeCount: number,
  pairs: Uint32Array,
  weights: Float64Array,
  sizes: Float64Array,
  options: Pick<HierarchyOptions, "matchingRounds" | "minShrinkRatio">,
): { mapping: Uint32Array; count: number } {
  const scores = matchScores(pairs, weights, sizes);
  const partner = mutualMatching(nodeCount, pairs, scores, options.matchingRounds);
  const merges: number[] = [];
  for (let node = 0; node < nodeCount; node += 1) {
    if (partner[node] > node) merges.push(node, partner[node]);
  }
  const matched = groupLabels(nodeCount, merges);
  if (matched.count <= nodeCount * options.minShrinkRatio) return matched;
  const best = bestNeighbour(nodeCount, pairs, scores, null);
  const stranded: number[] = [];
  for (let node = 0; node < nodeCount; node += 1) {
    if (partner[node] < 0 && best[node] >= 0) stranded.push(node);
  }
  if (stranded.length === 0) return matched;
  return groupLabels(
    nodeCount,
    merges.concat(strandedMerges(stranded, best, matched.mapping)),
  );
}

export function buildHierarchy(
  nodeCount: number,
  pairs: Uint32Array,
  weights: Float64Array,
  options: HierarchyOptions,
): Hierarchy {
  const levels: CoarseLevel[] = [];
  let count = nodeCount;
  let currentPairs = pairs;
  let currentWeights = weights;
  let sizes = new Float64Array(nodeCount).fill(1);
  while (count > options.coarsestNodeLimit && levels.length < options.maxLevels) {
    const { mapping, count: coarseCount } = matchLevel(
      count,
      currentPairs,
      currentWeights,
      sizes,
      options,
    );
    // A rung that barely shrinks would only add a level of cost. The rescue
    // guarantees real progress on any connected graph, so this is a guard
    // against degenerate input, not a tuning knob.
    if (coarseCount >= count * 0.95) break;
    levels.push({
      mapping,
      fineNodeCount: count,
      finePairs: currentPairs,
      fineWeights: currentWeights,
      coarseNodeCount: coarseCount,
    });
    const coarseSizes = new Float64Array(coarseCount);
    for (let node = 0; node < count; node += 1) {
      coarseSizes[mapping[node]] += sizes[node];
    }
    const contracted = contractPairs(
      { pairs: currentPairs, weights: currentWeights },
      mapping,
      coarseCount,
    );
    currentPairs = contracted.pairs;
    currentWeights = contracted.weights;
    sizes = coarseSizes;
    count = coarseCount;
  }
  return {
    coarsestNodeCount: count,
    coarsestPairs: currentPairs,
    coarsestWeights: currentWeights,
    levels,
  };
}
