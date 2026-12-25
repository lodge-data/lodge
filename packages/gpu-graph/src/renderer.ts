/**
 * ``GpuGraph``: a framework-free graph canvas over a streaming data source.
 *
 * It composes the same pieces a production canvas uses (the layers, the camera
 * math, the tile cache, the label declutter) behind one small API:
 *
 *   const graph = new GpuGraph({ container, source });
 *   graph.fit();
 *   graph.destroy();
 *
 * The camera drives everything. Each view change is reported to the streamer,
 * which asks the source for the most important nodes in the tile around the
 * viewport once the camera rests. The window that comes back is laid out as
 * GPU buffers once; zooming and panning after that only move the camera.
 */

import type {
  Deck,
  Layer,
  OrthographicView,
  OrthographicViewState,
  PickingInfo,
  ViewStateChangeParameters,
} from "@deck.gl/core";
import {
  gpuEdgeLodLimitForZoom,
  viewportBoundsFromState,
  type ViewportBounds,
} from "./bounds.ts";
import { ClickTracker } from "./click.ts";
import { DEFAULT_LABEL_COLOR } from "./colors.ts";
import { createGraphDeck } from "./deck.ts";
import { ARROW_BASE_EDGE_LIMIT, edgeArrowWorldLength } from "./edgeArrows.ts";
import { NODE_PICKING_RADIUS_PX } from "./lasso.ts";
import { shouldFitView, type FitViewRecord } from "./fit.ts";
import {
  declutterLabels,
  labelBoxSize,
  labelDisplayText,
  quantizeLabelZoom,
  type LabelAnchor,
} from "./labels.ts";
import {
  AMBIENT_LABEL_BUDGET,
  createEdgeArrowLayer,
  createEdgeLayer,
  createHighlightNodeLayer,
  createLabelLayer,
  createNodeLayer,
  LABEL_FONT_SIZE,
  LABEL_NODE_GAP_PX,
  NODE_LAYER_ID,
  NODE_RADIUS_MAX_PX,
  NODE_RADIUS_MIN_PX,
  nodeLabelAnchor,
  type GraphLabelDatum,
} from "./layers.ts";
import { buildWindowScene, type WindowScene } from "./scene.ts";
import type { GraphWindow, GraphWindowSource } from "./streaming/source.ts";
import {
  createViewportStreamer,
  type ViewportStreamer,
} from "./streaming/streamer.ts";
import { selectTopIndices } from "./topK.ts";
import {
  DEFAULT_VIEW_STATE,
  fitSceneViewState,
  MAX_VIEW_ZOOM,
  MIN_VIEW_ZOOM,
  normalizeViewState,
  type Size,
  type ViewState,
} from "./viewport.ts";
import { isWebglAvailable } from "./webgl.ts";

export interface GpuGraphNodeEvent {
  /** The node's stable id from the source. */
  id: number;
  /** Its index in the current window. */
  index: number;
  label: string | null;
  x: number;
  y: number;
}

export interface GpuGraphOptions {
  container: HTMLDivElement;
  source: GraphWindowSource;
  /** Most nodes drawn at once. Default 100,000. */
  maxNodes?: number;
  /** Most edges drawn at once. Default 200,000. */
  maxEdges?: number;
  /** Draw decluttered labels for the most connected nodes. Default true. */
  labels?: boolean;
  /** Draw arrowheads on edges (small windows only). Default false. */
  directed?: boolean;
  /** Edges drawn at a zoom, or ``null`` for every edge in the window. The
   *  default thins edges when zoomed far out, where thousands of overlapping
   *  lines read as a grey wash. Its bands assume a layout a few thousand
   *  units across; pass your own for a much larger or smaller layout. */
  edgeLimitForZoom?: (zoom: number) => number | null;
  onNodeClick?: (node: GpuGraphNodeEvent | null) => void;
  onNodeHover?: (node: GpuGraphNodeEvent | null) => void;
  /** Called each time a window is drawn. */
  onWindow?: (window: GraphWindow, stats: GpuGraphStats) => void;
  /** Called when the WebGL device or a window request fails. Defaults to
   *  ``console.error``, so a failure is never silent. */
  onError?: (error: unknown) => void;
}

export interface GpuGraphStats {
  loadedNodes: number;
  drawnEdges: number;
  /** True when the visible tile held more nodes than ``maxNodes``. */
  windowHasMore: boolean;
  /** Frames per second over the last 120 frames of continuous drawing
   *  (idle pauses between interactions excluded). */
  fps: number;
  /** Median and 95th-percentile frame interval over the same span. */
  frameMsP50: number;
  frameMsP95: number;
  /** Time from request to drawn scene for the last window, in ms. */
  lastWindowMs: number;
  zoom: number;
}

const FRAME_SAMPLE_LIMIT = 120;

/** A label candidate with its text decoded and box measured once per window. */
interface LabelCandidate {
  index: number;
  text: string;
  box: { width: number; height: number };
}

/** Deck draws only when something changes, so the gap between two draws is
 *  either a frame of continuous motion or an idle pause between interactions.
 *  Gaps longer than this are idle pauses and are not counted as frames. Long
 *  stalls during motion are still visible to a benchmark that times
 *  ``requestAnimationFrame`` directly, as the demo's does. */
const IDLE_GAP_MS = 250;

/** The value at ``fraction`` of an ascending-sorted sample. */
export function percentile(sorted: number[], fraction: number): number {
  if (sorted.length === 0) return 0;
  const index = Math.min(
    sorted.length - 1,
    Math.max(0, Math.round(fraction * (sorted.length - 1))),
  );
  return sorted[index];
}

export class GpuGraph {
  private readonly options: GpuGraphOptions;
  private readonly deck: Deck<OrthographicView> | null;
  private readonly streamer: ViewportStreamer;
  private readonly resizeObserver: ResizeObserver;
  private viewState: ViewState = DEFAULT_VIEW_STATE;
  private size: Size = { width: 1, height: 1 };
  private scene: WindowScene | null = null;
  private window: GraphWindow | null = null;
  private extent: ViewportBounds | null = null;
  private lastFit: FitViewRecord | null = null;
  private fitToken = 0;
  private arrowLength = 0;
  private hovered: number | null = null;
  /** Per-window label inputs, decoded once: candidate indices in rank
   *  order with their display text and measured box. */
  private labelCandidates: LabelCandidate[] = [];
  /** Edge, arrow and node layers for one (scene, drawn edge count). Hover and
   *  label changes reuse them, so their attributes are not uploaded again. */
  /** Scene and label inputs built for a window, kept for as long as the
   *  window object is (the streamer's tile cache holds it). Per instance,
   *  because the label inputs depend on this renderer's options. */
  private readonly preparedWindows = new WeakMap<
    GraphWindow,
    { scene: WindowScene; labelCandidates: LabelCandidate[] }
  >();
  private baseLayers: { scene: WindowScene; drawn: number; layers: Layer[] } | null = null;
  private labels: GraphLabelDatum[] = [];
  private labelZoom = Number.NaN;
  private frameTimes: number[] = [];
  private frames = 0;
  private lastFrameAt = 0;
  private windowRequestedAt = 0;
  private lastWindowMs = 0;
  private destroyed = false;
  private readonly clickTracker = new ClickTracker();
  // Clicks are recognized here, not by deck.gl's tap timer (see click.ts).
  private readonly pointerListeners: [string, (event: PointerEvent) => void][] = [
    ["pointerdown", (event) => this.clickTracker.down(event)],
    ["pointermove", (event) => this.clickTracker.move(event)],
    ["pointercancel", () => this.clickTracker.cancel()],
    ["pointerup", (event) => this.handlePointerUp(event)],
  ];
  private edgeLimitPolicy: (zoom: number) => number | null;

  constructor(options: GpuGraphOptions) {
    this.options = options;
    this.edgeLimitPolicy = options.edgeLimitForZoom ?? gpuEdgeLodLimitForZoom;
    if (!isWebglAvailable()) {
      throw new Error("gpu-graph: WebGL is not available in this browser.");
    }
    this.deck = createGraphDeck({
      parent: options.container,
      viewId: "gpu-graph",
      controller: { dragPan: true, scrollZoom: { smooth: false }, doubleClickZoom: true },
      onViewStateChange: (params) => this.handleViewStateChange(params),
      getCursor: ({ isDragging, isHovering }) =>
        isDragging ? "grabbing" : isHovering ? "pointer" : "grab",
      onDeviceError: (error) => this.reportError(error),
      onAfterRender: () => this.recordFrame(),
    });
    if (!this.deck) {
      throw new Error("gpu-graph: the WebGL device failed to initialize.");
    }
    this.deck.setProps({
      onHover: (info: PickingInfo) => this.handleHover(info),
    });
    this.streamer = createViewportStreamer({
      source: options.source,
      maxNodes: options.maxNodes ?? 100_000,
      maxEdges: options.maxEdges ?? 200_000,
      onWindow: (window) => this.showWindow(window),
      onError: (error) => this.reportError(error),
    });
    for (const [type, listener] of this.pointerListeners) {
      options.container.addEventListener(type, listener as EventListener);
    }
    this.resizeObserver = new ResizeObserver(() => this.measure());
    this.resizeObserver.observe(options.container);
    this.measure();
    void options.source.extent().then(
      (extent) => {
        if (this.destroyed) return;
        this.extent = extent;
        this.fit();
      },
      (error: unknown) => this.reportError(error),
    );
  }

  /** Frame the whole graph. */
  private reportError(error: unknown): void {
    if (this.options.onError) this.options.onError(error);
    else console.error("gpu-graph:", error);
  }

  fit(): void {
    this.fitToken += 1;
    this.applyFit();
  }

  /** Change how many nodes and edges are drawn at once. */
  setBudget(maxNodes: number, maxEdges: number): void {
    this.windowRequestedAt = performance.now();
    this.streamer.setBudget(maxNodes, maxEdges);
  }

  /** Move the camera. ``zoom`` is log2 pixels per layout unit. */
  setView(view: { x: number; y: number; zoom: number }): void {
    this.updateView({ target: [view.x, view.y, 0], zoom: view.zoom });
  }

  getView(): { x: number; y: number; zoom: number } {
    return {
      x: this.viewState.target[0],
      y: this.viewState.target[1],
      zoom: this.viewState.zoom,
    };
  }

  stats(): GpuGraphStats {
    const sorted = [...this.frameTimes].sort((a, b) => a - b);
    const total = this.frameTimes.reduce((sum, value) => sum + value, 0);
    return {
      loadedNodes: this.scene?.nodeCount ?? 0,
      drawnEdges: this.drawnEdgeCount(),
      windowHasMore: this.window?.hasMore ?? false,
      fps: total > 0 ? (this.frameTimes.length * 1000) / total : 0,
      frameMsP50: percentile(sorted, 0.5),
      frameMsP95: percentile(sorted, 0.95),
      lastWindowMs: this.lastWindowMs,
      zoom: this.viewState.zoom,
    };
  }

  /** True when the window on screen is the one for where the camera rests:
   *  no camera move is pending and no window request is in flight. */
  isSettled(): boolean {
    return this.streamer.isIdle();
  }

  /** Frames rendered since construction. */
  frameCount(): number {
    return this.frames;
  }

  /** Replace the zoom-to-edge-budget policy; ``null`` draws every edge in
   *  the window at every zoom. */
  setEdgeLimitForZoom(policy: ((zoom: number) => number | null) | null): void {
    this.edgeLimitPolicy = policy ?? (() => null);
    this.renderLayers();
  }

  /** Force a redraw next frame, for frame-rate measurement. */
  redraw(): void {
    this.deck?.redraw("gpu-graph: redraw requested");
  }

  destroy(): void {
    this.destroyed = true;
    for (const [type, listener] of this.pointerListeners) {
      this.options.container.removeEventListener(type, listener as EventListener);
    }
    this.resizeObserver.disconnect();
    this.streamer.destroy();
    this.deck?.finalize();
  }

  private recordFrame(): void {
    this.frames += 1;
    const now = performance.now();
    if (this.lastFrameAt > 0 && now - this.lastFrameAt <= IDLE_GAP_MS) {
      this.frameTimes.push(now - this.lastFrameAt);
      if (this.frameTimes.length > FRAME_SAMPLE_LIMIT) this.frameTimes.shift();
    }
    this.lastFrameAt = now;
  }

  private measure(): void {
    const rect = this.options.container.getBoundingClientRect();
    const size = {
      width: Math.max(1, Math.round(rect.width)),
      height: Math.max(1, Math.round(rect.height)),
    };
    if (size.width === this.size.width && size.height === this.size.height) {
      return;
    }
    this.size = size;
    this.deck?.setProps({ width: size.width, height: size.height });
    this.applyFit();
    this.reportViewport();
  }

  private applyFit(): void {
    if (!this.extent) return;
    if (!shouldFitView(this.lastFit, this.fitToken, this.size)) return;
    this.lastFit = {
      fitToken: this.fitToken,
      width: this.size.width,
      height: this.size.height,
    };
    this.updateView(
      fitSceneViewState(this.extent, this.scene ?? { nodeCount: 0, nodeRadii: [] }, this.size),
    );
  }

  private handleViewStateChange(
    params: ViewStateChangeParameters<OrthographicViewState>,
  ): void {
    this.updateView(normalizeViewState(params.viewState));
  }

  private updateView(next: ViewState): void {
    const zoom = Math.min(MAX_VIEW_ZOOM, Math.max(MIN_VIEW_ZOOM, next.zoom));
    const previousZoom = this.viewState.zoom;
    this.viewState = { target: next.target, zoom };
    this.deck?.setProps({ viewState: { ...this.viewState } });
    if (this.edgeLimitPolicy(previousZoom) !== this.edgeLimitPolicy(zoom)) {
      this.renderLayers();
    }
    this.refreshLabels(false);
    this.reportViewport();
  }

  private reportViewport(): void {
    if (this.size.width <= 1 || this.size.height <= 1) return;
    this.windowRequestedAt = performance.now();
    this.streamer.update(viewportBoundsFromState(this.viewState, this.size));
  }

  private showWindow(window: GraphWindow): void {
    if (this.destroyed) return;
    this.window = window;
    // The streamer replays cached windows when the camera returns to a tile;
    // the scene and label inputs built for that window are reused with it.
    let prepared = this.preparedWindows.get(window);
    if (!prepared) {
      const scene = buildWindowScene(window);
      prepared = { scene, labelCandidates: this.rankLabelCandidates(window, scene) };
      this.preparedWindows.set(window, prepared);
    }
    this.scene = prepared.scene;
    this.labelCandidates = prepared.labelCandidates;
    this.hovered = null;
    if (this.options.directed && this.scene.edgeWidths.length > 0) {
      this.arrowLength = edgeArrowWorldLength(
        this.scene.edgeSourcePositions,
        this.scene.edgeTargetPositions,
        this.scene.edgeWidths.length,
        this.scene.nodeRadii,
      );
    }
    this.refreshLabels(true);
    this.renderLayers();
    this.lastWindowMs = performance.now() - this.windowRequestedAt;
    this.options.onWindow?.(window, this.stats());
  }

  private drawnEdgeCount(): number {
    if (!this.scene) return 0;
    const limit = this.edgeLimitPolicy(this.viewState.zoom);
    const total = this.scene.edgeWidths.length;
    return limit === null ? total : Math.min(total, limit);
  }

  private visibleScene(): WindowScene | null {
    const scene = this.scene;
    if (!scene) return null;
    const drawn = this.drawnEdgeCount();
    if (drawn === scene.edgeWidths.length) return scene;
    // Edges arrive most important first, so the zoom's edge budget is a
    // prefix: a subarray view, not a copy.
    return {
      ...scene,
      edgeSourcePositions: scene.edgeSourcePositions.subarray(0, drawn * 3),
      edgeTargetPositions: scene.edgeTargetPositions.subarray(0, drawn * 3),
      edgeColors: scene.edgeColors.subarray(0, drawn * 4),
      edgeWidths: scene.edgeWidths.subarray(0, drawn),
    };
  }

  private renderLayers(): void {
    if (!this.scene || !this.deck) return;
    const drawn = this.drawnEdgeCount();
    if (this.baseLayers?.scene !== this.scene || this.baseLayers.drawn !== drawn) {
      const visible = this.visibleScene();
      if (!visible) return;
      const base: Layer[] = [createEdgeLayer(visible)];
      if (this.options.directed && drawn <= ARROW_BASE_EDGE_LIMIT) {
        base.push(createEdgeArrowLayer(visible, this.arrowLength));
      }
      base.push(createNodeLayer(visible));
      this.baseLayers = { scene: this.scene, drawn, layers: base };
    }
    const scene = this.scene;
    const layers: Layer[] = [...this.baseLayers.layers];
    const hovered = this.hovered;
    if (hovered !== null) {
      // The overlay resolves ids to indices; the hovered node is already an
      // index, so the one id it is given resolves to it directly.
      layers.push(createHighlightNodeLayer(scene, ["hovered"], () => hovered));
    }
    if (this.labels.length > 0) layers.push(createLabelLayer(this.labels));
    this.deck.setProps({ layers });
  }

  private rankLabelCandidates(window: GraphWindow, scene: WindowScene): LabelCandidate[] {
    const labelAt = window.labelAt;
    if (!labelAt || this.options.labels === false) return [];
    return selectTopIndices({
      count: scene.nodeCount,
      scoreAt: (index) => scene.nodeDegree[index] * 1e3 + scene.nodeRadii[index],
      limit: AMBIENT_LABEL_BUDGET,
      admit: (index) => labelAt(index) !== null,
    }).map((index) => {
      const text = labelDisplayText(labelAt(index) ?? "");
      return { index, text, box: labelBoxSize(text, LABEL_FONT_SIZE) };
    });
  }

  /** Rebuild drawn labels when the window changed or the zoom crossed a
   *  label step. Panning alone keeps the set: boxes move together. */
  private refreshLabels(force: boolean): void {
    const scene = this.scene;
    const zoom = quantizeLabelZoom(this.viewState.zoom);
    if (!force && zoom === this.labelZoom) return;
    this.labelZoom = zoom;
    if (!scene || this.labelCandidates.length === 0) {
      if (this.labels.length > 0) {
        this.labels = [];
        if (!force) this.renderLayers();
      }
      return;
    }
    const scale = Math.pow(2, zoom);
    const kept = declutterLabels(this.labelCandidates, {
      anchor: ({ index, box }): LabelAnchor => {
        const radiusPx = Math.min(
          NODE_RADIUS_MAX_PX,
          Math.max(NODE_RADIUS_MIN_PX, scene.nodeRadii[index] * scale),
        );
        return {
          x: scene.nodePositions[index * 3] * scale,
          y: scene.nodePositions[index * 3 + 1] * scale + radiusPx,
          offsetY: LABEL_NODE_GAP_PX,
          width: box.width,
          height: box.height,
        };
      },
    });
    this.labels = kept.map(({ index, text }) => {
      const anchor = nodeLabelAnchor(
        scene.nodePositions[index * 3],
        scene.nodePositions[index * 3 + 1],
        scene.nodeRadii[index],
      );
      return {
        id: String(scene.nodeIds[index]),
        label: text,
        position: anchor.position,
        offset: anchor.offset,
        color: DEFAULT_LABEL_COLOR,
        rank: {
          tier: "ambient",
          degree: scene.nodeDegree[index],
          radius: scene.nodeRadii[index],
        },
      };
    });
    if (!force) this.renderLayers();
  }

  private nodeEvent(index: number): GpuGraphNodeEvent | null {
    const scene = this.scene;
    if (!scene || index < 0 || index >= scene.nodeCount) return null;
    return {
      id: scene.nodeIds[index],
      index,
      label: this.window?.labelAt?.(index) ?? null,
      x: scene.nodePositions[index * 3],
      y: scene.nodePositions[index * 3 + 1],
    };
  }

  private pickedIndex(info: PickingInfo): number {
    return info.layer?.id === NODE_LAYER_ID && typeof info.index === "number"
      ? info.index
      : -1;
  }

  private handleHover(info: PickingInfo): void {
    const index = this.pickedIndex(info);
    const next = index >= 0 ? index : null;
    if (next === this.hovered) return;
    this.hovered = next;
    this.renderLayers();
    this.options.onNodeHover?.(next === null ? null : this.nodeEvent(next));
  }

  private handlePointerUp(event: PointerEvent): void {
    if (!this.clickTracker.up(event) || !this.deck || !this.options.onNodeClick) return;
    const rect = this.options.container.getBoundingClientRect();
    const info = this.deck.pickObject({
      x: event.clientX - rect.left,
      y: event.clientY - rect.top,
      radius: NODE_PICKING_RADIUS_PX,
      layerIds: [NODE_LAYER_ID],
    });
    const index = info ? this.pickedIndex(info) : -1;
    this.options.onNodeClick(index >= 0 ? this.nodeEvent(index) : null);
  }
}
