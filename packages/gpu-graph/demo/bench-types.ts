/** The demo's benchmark result, shared by the page that measures it and the
 *  script that drives a real Chrome to collect it. */

export type BudgetMode = "stream" | "all";

export interface ModeResult {
  mode: BudgetMode;
  seconds: number;
  frames: number;
  deckRenders: number;
  fps: number;
  frameMsP50: number;
  frameMsP95: number;
  frameMsP99: number;
  frameMsMax: number;
  drawnNodes: number;
  drawnEdges: number;
  /** Request-to-drawn time for a window after a five-level zoom-in. */
  zoomedWindowMs: number;
  zoomedWindowNodes: number;
}

export interface BenchResult {
  graph: string;
  nodeCount: number;
  edgeCount: number;
  decodeMs: number;
  indexMs: number;
  firstWindowMs: number;
  gpu: string;
  devicePixelRatio: number;
  viewport: { width: number; height: number };
  userAgent: string;
  modes: ModeResult[];
}
