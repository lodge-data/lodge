/**
 * Precompute a layout for a graph of any size, and the importance rank the
 * renderer streams by.
 *
 * Components are laid out independently and packed on a sunflower spiral,
 * largest in the middle. A component larger than the coarsest limit gets the
 * multilevel treatment: solve the coarsest graph with full d3 physics, then
 * interpolate each finer level from its supernodes and refine it with a short,
 * distance-bounded pass. Small components get one ordinary d3 simulation each.
 *
 * The physics is d3-force (via d3-force-3d in two dimensions), so a laid-out
 * graph has the look people already know from d3, at a scale d3 alone cannot
 * reach.
 */

import {
  forceCenter,
  forceManyBody,
  forceSimulation,
  type SimulationNode,
} from "d3-force-3d";
import { buildHierarchy, type CoarseLevel } from "./coarsen.ts";
import { canonicalEdges, splitComponents, type Component } from "./graph.ts";
import { packedLinkForce } from "./packedLinkForce.ts";

const GOLDEN_ANGLE = Math.PI * (3 - Math.sqrt(5));
const D3_INITIAL_RADIUS = 10;
const D3_ALPHA_DECAY = 0.0228;
const D3_MAX_LINK_MULTIPLICITY = 24;
const CLUSTER_MIN_RADIUS = 230;
const CLUSTER_RADIUS_PER_SQRT_NODE = 58;
const COARSEST_NODE_LIMIT = 2_000;
const MAX_LEVELS = 32;
const MATCHING_ROUNDS = 6;
const MIN_SHRINK_RATIO = 0.6;
const COARSEST_ITERATIONS = 400;
const REFINE_ITERATIONS = 20;
const REFINE_ALPHA = 0.25;
const REFINE_ALPHA_DECAY = 0.05;
const REFINE_DISTANCE_MAX = 400;
const REFINE_THETA = 1.5;
const SIBLING_OFFSET = 15;
const SMALL_COMPONENT_MIN_ITERATIONS = 60;
const SMALL_COMPONENT_MAX_ITERATIONS = 400;
const SMALL_COMPONENT_ITERATIONS_PER_DOUBLING = 30;

export interface LayoutProgress {
  stage: "prepare" | "coarsen" | "coarsest" | "refine" | "small" | "pack";
  nodes: number;
  seconds: number;
}

export interface LayoutOptions {
  onProgress?: (progress: LayoutProgress) => void;
}

export interface LayoutResult {
  /** x, y per node. */
  positions: Float32Array;
  /** 0 is the most important node: highest degree, ties by lowest index. */
  lodRank: Uint32Array;
  componentCount: number;
  levelCount: number;
  seconds: number;
}

/** d3's default node placement: a deterministic sunflower spiral. */
export function phyllotaxisSeeds(
  count: number,
  radius = D3_INITIAL_RADIUS,
): Float64Array {
  const seeds = new Float64Array(count * 2);
  for (let index = 0; index < count; index += 1) {
    const distance = radius * Math.sqrt(0.5 + index);
    const angle = index * GOLDEN_ANGLE;
    seeds[index * 2] = distance * Math.cos(angle);
    seeds[index * 2 + 1] = distance * Math.sin(angle);
  }
  return seeds;
}

/**
 * Repeat each edge by a damped multiplicity so weight becomes link strength.
 * d3's link force has no weight input. Contraction concentrates weight fast,
 * so the count is square-root damped and capped, or one coarse edge standing
 * for forty thousand fine ones would drag its level into a point.
 */
export function weightedLinks(
  pairs: Uint32Array,
  weights: Float64Array,
): Int32Array {
  let total = 0;
  const counts = new Uint8Array(weights.length);
  for (let pair = 0; pair < weights.length; pair += 1) {
    const count = Math.min(
      D3_MAX_LINK_MULTIPLICITY,
      Math.max(1, Math.round(Math.sqrt(Math.max(weights[pair], 1)))),
    );
    counts[pair] = count;
    total += count;
  }
  const links = new Int32Array(total * 2);
  let cursor = 0;
  for (let pair = 0; pair < weights.length; pair += 1) {
    for (let repeat = 0; repeat < counts[pair]; repeat += 1) {
      links[cursor * 2] = pairs[pair * 2];
      links[cursor * 2 + 1] = pairs[pair * 2 + 1];
      cursor += 1;
    }
  }
  return links;
}

interface ForceRun {
  seeds: Float64Array;
  links: Int32Array;
  iterations: number;
  alpha: number;
  alphaDecay: number;
  distanceMax: number;
  theta: number;
}

/** One d3 simulation, ticked to completion. Returns x, y per node. */
export function runForce(run: ForceRun): Float64Array {
  const count = run.seeds.length / 2;
  const nodes: SimulationNode[] = new Array(count);
  for (let index = 0; index < count; index += 1) {
    nodes[index] = {
      index,
      x: run.seeds[index * 2],
      y: run.seeds[index * 2 + 1],
      vx: 0,
      vy: 0,
    };
  }
  if (run.links.length > 0 && run.iterations > 0) {
    const charge = forceManyBody();
    if (run.distanceMax > 0) charge.distanceMax(run.distanceMax);
    if (run.theta > 0) charge.theta(run.theta);
    forceSimulation(nodes, 2)
      .force("link", packedLinkForce(run.links))
      .force("charge", charge)
      .force("center", forceCenter())
      .stop()
      .alpha(run.alpha)
      .alphaDecay(run.alphaDecay)
      .alphaMin(0)
      .tick(run.iterations);
  }
  const out = new Float64Array(count * 2);
  for (let index = 0; index < count; index += 1) {
    out[index * 2] = Number.isFinite(nodes[index].x) ? nodes[index].x : 0;
    out[index * 2 + 1] = Number.isFinite(nodes[index].y) ? nodes[index].y : 0;
  }
  return out;
}

/**
 * Seed every fine node from its supernode and spread siblings around it.
 * Expanding by ``sqrt(fine / coarse)`` holds nodes-per-area constant as the
 * graph doubles, so refinement starts at working scale instead of having to
 * blow a collapsed blob back open.
 */
export function interpolate(
  coarse: Float64Array,
  level: CoarseLevel,
): Float64Array {
  const expand = Math.sqrt(
    level.fineNodeCount / Math.max(1, level.coarseNodeCount),
  );
  const seen = new Uint32Array(level.coarseNodeCount);
  const seeds = new Float64Array(level.fineNodeCount * 2);
  for (let node = 0; node < level.fineNodeCount; node += 1) {
    const parent = level.mapping[node];
    let x = coarse[parent * 2] * expand;
    let y = coarse[parent * 2 + 1] * expand;
    const rank = seen[parent];
    seen[parent] = rank + 1;
    if (rank > 0) {
      const angle = node * GOLDEN_ANGLE;
      const radius = SIBLING_OFFSET * Math.sqrt(rank);
      x += radius * Math.cos(angle);
      y += radius * Math.sin(angle);
    }
    seeds[node * 2] = x;
    seeds[node * 2 + 1] = y;
  }
  return seeds;
}

function multilevelPositions(
  component: Component,
  report: (stage: LayoutProgress["stage"], nodes: number) => void,
): { positions: Float64Array; levels: number } {
  const size = component.nodes.length;
  report("coarsen", size);
  const hierarchy = buildHierarchy(size, component.pairs, component.weights, {
    coarsestNodeLimit: COARSEST_NODE_LIMIT,
    maxLevels: MAX_LEVELS,
    matchingRounds: MATCHING_ROUNDS,
    minShrinkRatio: MIN_SHRINK_RATIO,
  });
  report("coarsest", hierarchy.coarsestNodeCount);
  let positions = runForce({
    seeds: phyllotaxisSeeds(hierarchy.coarsestNodeCount),
    links: weightedLinks(hierarchy.coarsestPairs, hierarchy.coarsestWeights),
    iterations: COARSEST_ITERATIONS,
    alpha: 1,
    alphaDecay: D3_ALPHA_DECAY,
    distanceMax: 0,
    theta: 0,
  });
  for (let index = hierarchy.levels.length - 1; index >= 0; index -= 1) {
    const level = hierarchy.levels[index];
    report("refine", level.fineNodeCount);
    positions = runForce({
      seeds: interpolate(positions, level),
      links: weightedLinks(level.finePairs, level.fineWeights),
      iterations: REFINE_ITERATIONS,
      alpha: REFINE_ALPHA,
      alphaDecay: REFINE_ALPHA_DECAY,
      // Global shape is settled by the coarser rungs, so fine levels only
      // need short-range repulsion. Bounding it keeps a 900k-node tick
      // affordable in Barnes-Hut.
      distanceMax: REFINE_DISTANCE_MAX,
      theta: REFINE_THETA,
    });
  }
  return { positions, levels: hierarchy.levels.length + 1 };
}

export function smallComponentIterations(size: number): number {
  if (size <= 1) return 0;
  const scaled =
    SMALL_COMPONENT_MIN_ITERATIONS +
    SMALL_COMPONENT_ITERATIONS_PER_DOUBLING * Math.log2(size);
  return Math.round(Math.min(SMALL_COMPONENT_MAX_ITERATIONS, scaled));
}

/** The canvas radius one component of this size is entitled to. */
export function clusterRadius(memberCount: number): number {
  return Math.max(
    CLUSTER_MIN_RADIUS,
    Math.sqrt(Math.max(memberCount, 1)) * CLUSTER_RADIUS_PER_SQRT_NODE,
  );
}

/**
 * Component centres, largest first, pushed out by the cumulative footprint so
 * the largest structure stays central and the long tail dusts outward. A ring
 * would put every hub on one circle and overlap the big ones into an arc.
 */
export function sunflowerCenters(sizes: readonly number[]): Float64Array {
  const centers = new Float64Array(sizes.length * 2);
  if (sizes.length === 0) return centers;
  let area = (2 * clusterRadius(sizes[0])) ** 2;
  for (let index = 1; index < sizes.length; index += 1) {
    const footprint = 2 * clusterRadius(sizes[index]);
    area += footprint * footprint;
    const radius = Math.sqrt(area / Math.PI);
    const angle = index * GOLDEN_ANGLE;
    centers[index * 2] = radius * Math.cos(angle);
    centers[index * 2 + 1] = radius * Math.sin(angle);
  }
  return centers;
}

/** Recentre local coordinates and scale them to the packed footprint. */
function placeComponent(
  local: Float64Array,
  component: Component,
  centerX: number,
  centerY: number,
  out: Float32Array,
): void {
  const size = component.nodes.length;
  let meanX = 0;
  let meanY = 0;
  for (let index = 0; index < size; index += 1) {
    meanX += local[index * 2];
    meanY += local[index * 2 + 1];
  }
  meanX /= size;
  meanY /= size;
  let maxRadius = 0;
  for (let index = 0; index < size; index += 1) {
    const dx = local[index * 2] - meanX;
    const dy = local[index * 2 + 1] - meanY;
    maxRadius = Math.max(maxRadius, Math.hypot(dx, dy));
  }
  const scale = maxRadius > 1e-9 ? clusterRadius(size) / maxRadius : 1;
  for (let index = 0; index < size; index += 1) {
    const node = component.nodes[index];
    out[node * 2] = (local[index * 2] - meanX) * scale + centerX;
    out[node * 2 + 1] = (local[index * 2 + 1] - meanY) * scale + centerY;
  }
}

/** Global importance: highest degree first, ties by lowest index. Ranking
 *  once over the whole graph is what keeps streamed windows coherent. */
export function degreeLodRank(
  nodeCount: number,
  edges: Uint32Array,
): Uint32Array {
  const degree = new Uint32Array(nodeCount);
  for (let index = 0; index < edges.length; index += 1) degree[edges[index]] += 1;
  const order = new Uint32Array(nodeCount);
  for (let index = 0; index < nodeCount; index += 1) order[index] = index;
  order.sort((a, b) => degree[b] - degree[a] || a - b);
  const rank = new Uint32Array(nodeCount);
  for (let position = 0; position < nodeCount; position += 1) {
    rank[order[position]] = position;
  }
  return rank;
}

export function layoutGraph(
  nodeCount: number,
  edges: Uint32Array,
  options: LayoutOptions = {},
): LayoutResult {
  const started = performance.now();
  const report = (stage: LayoutProgress["stage"], nodes: number) =>
    options.onProgress?.({
      stage,
      nodes,
      seconds: (performance.now() - started) / 1000,
    });
  report("prepare", nodeCount);
  const components = splitComponents(nodeCount, canonicalEdges(nodeCount, edges));
  const positions = new Float32Array(nodeCount * 2);
  const centers = sunflowerCenters(components.map((c) => c.nodes.length));
  let levelCount = 0;
  let smallReported = false;
  components.forEach((component, index) => {
    const size = component.nodes.length;
    let local: Float64Array;
    if (size <= 1) {
      local = new Float64Array(size * 2);
    } else if (size > COARSEST_NODE_LIMIT) {
      const result = multilevelPositions(component, report);
      local = result.positions;
      levelCount = Math.max(levelCount, result.levels);
    } else {
      if (!smallReported) {
        report("small", size);
        smallReported = true;
      }
      local = runForce({
        seeds: phyllotaxisSeeds(size),
        links: weightedLinks(component.pairs, component.weights),
        iterations: smallComponentIterations(size),
        alpha: 1,
        alphaDecay: D3_ALPHA_DECAY,
        distanceMax: 0,
        theta: 0,
      });
    }
    placeComponent(local, component, centers[index * 2], centers[index * 2 + 1], positions);
  });
  report("pack", nodeCount);
  return {
    positions,
    lodRank: degreeLodRank(nodeCount, edges),
    componentCount: components.length,
    levelCount,
    seconds: (performance.now() - started) / 1000,
  };
}
