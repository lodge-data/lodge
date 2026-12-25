/**
 * Layout precompute, for Node. Not part of the browser entry point: it pulls in
 * d3-force-3d and is meant to run once, ahead of time, on the whole graph.
 *
 * ``layoutGraph`` lays a graph out and ranks its nodes. ``degreeLodRank`` ranks
 * nodes for a graph whose positions come from somewhere else.
 */

export {
  degreeLodRank,
  layoutGraph,
  type LayoutOptions,
  type LayoutProgress,
  type LayoutResult,
} from "./multilevel.ts";
