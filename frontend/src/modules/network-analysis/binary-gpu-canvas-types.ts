import type { GraphLabelDatum } from "@lodge-labs/gpu-graph";

export interface DragState {
  nodeId: string;
  nodeIndex: number;
  startScreen: [number, number];
  lastScreen: [number, number];
  originalWorld: [number, number];
  pointerOffset: [number, number];
  world: [number, number];
  group: Array<{
    nodeId: string;
    nodeIndex: number;
    originalWorld: [number, number];
  }>;
  originalChromeWorldPoints?: Array<[number, number]>;
  liveNodePositions?: Float32Array;
  liveEdgeSourcePositions?: Float32Array;
  liveEdgeTargetPositions?: Float32Array;
  liveLabels?: GraphLabelDatum[];
}

export interface LassoState {
  pointerId: number;
  points: Array<[number, number]>;
}

export interface SelectionChrome {
  selectedIds: ReadonlySet<string>;
  worldPoints: Array<[number, number]>;
}
