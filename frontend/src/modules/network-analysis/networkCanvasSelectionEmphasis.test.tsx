import { renderToStaticMarkup } from "react-dom/server";
import { expect, it } from "vitest";
import { buildBinaryGpuScene } from "./binaryGpuScene";
import { useBinaryGpuLabels } from "./useBinaryGpuLabels";
import { useNetworkCanvasPaint } from "./useNetworkCanvasPaint";
import type { GraphNode } from "./types";

const nodes: GraphNode[] = ["selected", "other"].map((id, x) => ({
  id,
  label: `Part ${id}`,
  entity_type: "part",
  x,
  y: 0,
  val: 4,
  mention_count: 1,
  source_document_count: 1,
  metrics: { degree: 1, pagerank: 0, betweenness: 0, community: 0 },
}));
const edge = {
  id: "edge",
  source: "selected",
  target: "other",
  relationship_type: "uses",
  weight: 1,
};

it("emphasizes the selected canvas name and restores the view on deselection", () => {
  function paint(selectedNodeId: string | null) {
    let callbacks: ReturnType<typeof useNetworkCanvasPaint> | undefined;
    function Probe() {
      callbacks = useNetworkCanvasPaint({
        nodes,
        selectedNodeId,
        shapeMode: "none",
        staticLayout: false,
        highlightedPath: [],
        highlightedNodeIds: [],
        selectedGroupSet: new Set(),
        size: { width: 400, height: 300 },
        hiddenIdsRef: { current: undefined },
        graphRef: { current: undefined },
        nodesRef: { current: nodes },
      });
      return null;
    }
    renderToStaticMarkup(<Probe />);
    const labels: { alpha: number; color: string; font: string }[] = [];
    const context = {
      globalAlpha: 1,
      fillStyle: "",
      font: "",
      textAlign: "",
      textBaseline: "",
      beginPath() {},
      arc() {},
      fill() {},
      fillText() {
        labels.push({
          alpha: this.globalAlpha,
          color: this.fillStyle,
          font: this.font,
        });
      },
    };
    const ctx = context as unknown as CanvasRenderingContext2D;
    nodes.forEach((node) => callbacks!.nodeCanvasObject(node, ctx, 2));
    expect(ctx.globalAlpha).toBe(1);
    return { labels, edge: callbacks!.linkColor(edge) };
  }
  const normal = paint(null);
  const selected = paint("selected");
  expect(selected.labels[0]).toMatchObject({ alpha: 1, color: "#00e5ff" });
  expect(selected.labels[0].font).toContain("bold");
  expect(selected.labels[1].alpha).toBe(0.15);
  expect(selected.edge).toBe("rgba(255, 255, 255, 0.025)");
  expect(paint(null)).toEqual(normal);
});

it("colors interaction and viewport labels consistently with selection", () => {
  const scene = buildBinaryGpuScene({
    nodes,
    edges: [edge],
    selectedNodeId: "selected",
    highlightedPath: [],
    includeAllLabels: false,
  });
  let colors: Record<string, number[]> = {};
  function Probe() {
    const { labelData } = useBinaryGpuLabels({
      scene,
      nodes,
      size: { width: 400, height: 300 },
      highlightedPath: [],
      highlightedNodeIds: [],
      selectedGroupNodeIds: [],
      selectedNodeId: "selected",
      interactionNodeIds: ["selected"],
      interactionIndexById: new Map([["selected", 0]]),
      viewportLabelBounds: null,
      getNodeIndexById: (id) => scene.getNodeIndexById(id),
      showLabels: true,
      zoom: 10,
    });
    colors = Object.fromEntries(
      labelData.map((label) => [label.id, label.color]),
    );
    return null;
  }
  renderToStaticMarkup(<Probe />);
  expect(colors.selected).toEqual([0, 229, 255, 255]);
  expect(colors.other[3]).toBeLessThan(colors.selected[3]);
});
