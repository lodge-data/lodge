import {
  createInMemoryWindowSource,
  decodeGraph,
  GpuGraph,
  gpuEdgeLodLimitForZoom,
  percentile,
  type GraphWindow,
  type GraphWindowSource,
  type StaticGraph,
} from "../src/index.ts";
import type { BenchResult, BudgetMode, ModeResult } from "./bench-types.ts";

/**
 * The demo: load a precomputed .ggraph, stream it through the in-memory
 * source, and measure frame times on a scripted camera path.
 *
 * ``?graph=name`` picks demo/data/<name>.ggraph (default g1m).
 * ``?bench=1`` runs the benchmark on load and publishes the result on
 * ``window.__gpuGraphBench`` for automated runs.
 */

declare global {
  interface Window {
    __gpuGraphBench?: BenchResult | { error: string };
  }
}

const element = <T extends HTMLElement>(id: string) => {
  const found = document.getElementById(id);
  if (!found) throw new Error(`demo: missing #${id}`);
  return found as T;
};

const params = new URLSearchParams(location.search);
const graphName = (params.get("graph") ?? "g1m").replace(/[^a-z0-9_-]/gi, "");
const status = element<HTMLDivElement>("status");
const hover = element<HTMLDivElement>("hover");
const budget = element<HTMLSelectElement>("budget");
const benchButton = element<HTMLButtonElement>("bench");

function gpuName(): string {
  const canvas = document.createElement("canvas");
  const gl = canvas.getContext("webgl2");
  if (!gl) return "unknown";
  const info = gl.getExtension("WEBGL_debug_renderer_info");
  const name = info
    ? String(gl.getParameter(info.UNMASKED_RENDERER_WEBGL))
    : String(gl.getParameter(gl.RENDERER));
  gl.getExtension("WEBGL_lose_context")?.loseContext();
  return name;
}

const nextFrame = () => new Promise<number>((resolve) => requestAnimationFrame(resolve));

function waitUntil(condition: () => boolean): Promise<void> {
  return new Promise((resolve) => {
    const check = () => {
      if (condition()) resolve();
      else setTimeout(check, 50);
    };
    check();
  });
}

/** Wait for the window the last camera or budget change asked for. */
function settle(graph: GpuGraph): Promise<void> {
  return waitUntil(() => graph.isSettled());
}

async function main(): Promise<void> {
  status.textContent = `Fetching ${graphName}.ggraph...`;
  const response = await fetch(`./${graphName}.ggraph`);
  if (!response.ok) {
    throw new Error(
      `${graphName}.ggraph is not in demo/data (HTTP ${response.status}). ` +
        `Generate it with: npm run layout -- --synthetic 1000000 -o demo/data/${graphName}.ggraph`,
    );
  }
  const bytes = await response.arrayBuffer();
  const decodeStarted = performance.now();
  const data: StaticGraph = decodeGraph(bytes);
  const decodeMs = performance.now() - decodeStarted;
  const indexStarted = performance.now();
  const streamed = createInMemoryWindowSource(data);
  const indexMs = performance.now() - indexStarted;
  // "Everything" mode measures the raw cost of drawing the whole graph, so it
  // must not also measure streaming: every request gets the same whole-graph
  // window, which the renderer recognises and does not rebuild.
  let mode: BudgetMode = "stream";
  let wholeGraph: Promise<GraphWindow> | null = null;
  const source: GraphWindowSource = {
    extent: () => streamed.extent(),
    fetchWindow: async (request) => {
      if (mode === "stream") return streamed.fetchWindow(request);
      const extent = await streamed.extent();
      if (!extent) return streamed.fetchWindow(request);
      wholeGraph ??= streamed.fetchWindow({
        bounds: extent,
        maxNodes: data.nodeCount,
        maxEdges: data.edgeCount,
      });
      return wholeGraph;
    },
  };
  element("dataset").textContent =
    `${data.nodeCount.toLocaleString()} nodes, ${data.edgeCount.toLocaleString()} edges, ` +
    `${(bytes.byteLength / 1e6).toFixed(1)} MB`;

  let windows = 0;
  let firstWindowMs = 0;
  const loadStarted = performance.now();
  const graph = new GpuGraph({
    container: element<HTMLDivElement>("graph"),
    source,
    maxNodes: 100_000,
    maxEdges: 200_000,
    onWindow: () => {
      windows += 1;
      if (windows === 1) firstWindowMs = performance.now() - loadStarted;
    },
    onNodeHover: (node) => {
      if (!node) {
        hover.style.display = "none";
        return;
      }
      hover.textContent = node.label ?? `node ${node.id}`;
      hover.style.display = "block";
    },
    onError: (error) => {
      status.textContent = `Error: ${error instanceof Error ? error.message : String(error)}`;
    },
  });
  addEventListener("pointermove", (event) => {
    hover.style.left = `${event.clientX + 14}px`;
    hover.style.top = `${event.clientY + 14}px`;
  });

  const applyMode = (next: BudgetMode) => {
    mode = next;
    if (mode === "all") {
      graph.setEdgeLimitForZoom(null);
      graph.setBudget(data.nodeCount, data.edgeCount);
    } else {
      graph.setEdgeLimitForZoom(gpuEdgeLodLimitForZoom);
      graph.setBudget(100_000, 200_000);
    }
  };
  budget.addEventListener("change", () => applyMode(budget.value as BudgetMode));

  setInterval(() => {
    const stats = graph.stats();
    element("nodes").textContent = stats.loadedNodes.toLocaleString();
    element("edges").textContent = stats.drawnEdges.toLocaleString();
    element("fps").textContent = stats.fps > 0 ? `${stats.fps.toFixed(0)} fps` : "idle";
    element("frames").textContent =
      stats.fps > 0 ? `${stats.frameMsP50.toFixed(1)} / ${stats.frameMsP95.toFixed(1)} ms` : "-";
    element("window").textContent = `${stats.lastWindowMs.toFixed(0)} ms`;
    element("zoom").textContent = stats.zoom.toFixed(2);
  }, 250);

  await waitUntil(() => windows > 0);
  status.textContent = "Drag to pan, scroll to zoom.";

  /** One scripted camera path: zoom in five levels on a drifting point, then
   *  back out. Every frame moves the camera, so every frame is a real draw. */
  const runPath = async (mode: BudgetMode, seconds: number): Promise<ModeResult> => {
    applyMode(mode);
    graph.fit();
    await settle(graph);
    const home = graph.getView();
    const intervals: number[] = [];
    const rendersBefore = graph.frameCount();
    let previous = await nextFrame();
    const started = previous;
    for (;;) {
      const now = await nextFrame();
      intervals.push(now - previous);
      previous = now;
      const t = (now - started) / 1000 / seconds;
      if (t >= 1) break;
      const depth = Math.sin(Math.PI * t) * 5;
      const drift = Math.sin(2 * Math.PI * t) * 0.15;
      const span = 2 ** -home.zoom * innerWidth;
      graph.setView({
        x: home.x + drift * span,
        y: home.y + drift * span * 0.5,
        zoom: home.zoom + depth,
      });
    }
    const sorted = [...intervals].sort((a, b) => a - b);
    const total = intervals.reduce((sum, value) => sum + value, 0);
    const stats = graph.stats();
    const deckRenders = graph.frameCount() - rendersBefore;
    // Streaming latency: rest the camera five levels in, off centre, and
    // time the window it asks for.
    const span = 2 ** -home.zoom * innerWidth;
    graph.setView({ x: home.x + span * 0.12, y: home.y - span * 0.08, zoom: home.zoom + 5 });
    await settle(graph);
    const zoomed = graph.stats();
    graph.fit();
    await settle(graph);
    return {
      mode,
      seconds: total / 1000,
      frames: intervals.length,
      deckRenders,
      fps: (intervals.length * 1000) / total,
      frameMsP50: percentile(sorted, 0.5),
      frameMsP95: percentile(sorted, 0.95),
      frameMsP99: percentile(sorted, 0.99),
      frameMsMax: sorted[sorted.length - 1] ?? 0,
      drawnNodes: stats.loadedNodes,
      drawnEdges: stats.drawnEdges,
      zoomedWindowMs: zoomed.lastWindowMs,
      zoomedWindowNodes: zoomed.loadedNodes,
    };
  };

  const benchmark = async () => {
    benchButton.disabled = true;
    const modes: ModeResult[] = [];
    for (const mode of ["stream", "all"] as const) {
      status.textContent = `Benchmarking ${mode}...`;
      modes.push(await runPath(mode, 8));
    }
    applyMode(budget.value as BudgetMode);
    const result: BenchResult = {
      graph: graphName,
      nodeCount: data.nodeCount,
      edgeCount: data.edgeCount,
      decodeMs,
      indexMs,
      firstWindowMs,
      gpu: gpuName(),
      devicePixelRatio: devicePixelRatio,
      viewport: { width: innerWidth, height: innerHeight },
      userAgent: navigator.userAgent,
      modes,
    };
    window.__gpuGraphBench = result;
    status.textContent = modes
      .map((m) => `${m.mode}: ${m.fps.toFixed(0)} fps, p95 ${m.frameMsP95.toFixed(1)} ms`)
      .join(" | ");
    console.info("gpu-graph benchmark", JSON.stringify(result));
    benchButton.disabled = false;
  };
  benchButton.addEventListener("click", () => void benchmark());
  if (params.get("bench") === "1") await benchmark();
}

main().catch((error: unknown) => {
  const message = error instanceof Error ? error.message : String(error);
  status.textContent = `Error: ${message}`;
  window.__gpuGraphBench = { error: message };
});
