import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { buildBinaryGpuScene } from "./binaryGpuScene";
import { PINNED_LABEL_BUDGET } from "@lodge-labs/gpu-graph";
import type { BinaryGpuScene } from "./binaryGpuScene";
import { useBinaryGpuLabels } from "./useBinaryGpuLabels";
import type { GraphNode } from "./types";

function makeNode(index: number): GraphNode {
  return {
    id: `n${index}`,
    label: `Node ${index}`,
    entity_type: "person",
    mention_count: 1,
    source_document_count: 1,
    metrics: { degree: 1, pagerank: 0, betweenness: 0, community: 0 },
    x: index,
    y: 0,
    val: 4,
  };
}

/** Probe component: runs the hook (useMemo works under server render) and
 *  serializes the ambient label ids so assertions read them from markup. */
function LabelProbe({
  scene,
  nodes,
  hiddenIds,
  interactionNodeIds = [],
  showLabels = true,
  highlightedNodeIds = [],
  // The fixture spaces nodes one world unit apart, so this has to be a zoom
  // at which those units are further apart than a label is wide -- otherwise
  // every name in the fixture genuinely overlaps and the declutter that now
  // runs downstream removes them, which would be it working, not failing.
  // These cases are about which nodes become CANDIDATES, upstream of that.
  zoom = 6,
}: {
  scene: BinaryGpuScene;
  nodes: GraphNode[];
  hiddenIds?: ReadonlySet<string>;
  interactionNodeIds?: string[];
  showLabels?: boolean;
  highlightedNodeIds?: string[];
  zoom?: number;
}) {
  const { labelData } = useBinaryGpuLabels({
    scene,
    nodes,
    size: { width: 1500, height: 950 },
    hiddenIds,
    highlightedPath: [],
    highlightedNodeIds,
    selectedGroupNodeIds: [],
    selectedNodeId: null,
    interactionIndexById: new Map(
      interactionNodeIds.map((id) => [id, scene.getNodeIndexById(id) ?? -1]),
    ),
    interactionNodeIds,
    viewportLabelBounds: null,
    getNodeIndexById: (id) => scene.getNodeIndexById(id),
    showLabels,
    zoom,
  });
  return <div data-labels={labelData.map((label) => label.id).join(",")} />;
}

describe("useBinaryGpuLabels small-view labeling", () => {
  it("labels all VISIBLE nodes when a filter hides most of a large graph", () => {
    // 200-node buffer, 185 hidden by filter -> 15 visible. nodeCount stays
    // 200, so the check must key on nodeStats.visible (regression: a hop-
    // filtered view of a 314K graph showed no labels).
    const nodes = Array.from({ length: 200 }, (_, i) => makeNode(i));
    const hiddenIds = new Set(
      Array.from({ length: 185 }, (_, i) => `n${i + 15}`),
    );
    const scene = buildBinaryGpuScene({
      nodes,
      edges: [],
      highlightedPath: [],
      selectedNodeId: null,
      includeAllLabels: false,
      hiddenIds,
    });
    expect(scene.nodeStats.visible).toBe(15);
    const html = renderToStaticMarkup(
      <LabelProbe scene={scene} nodes={nodes} hiddenIds={hiddenIds} />,
    );
    for (let i = 0; i < 15; i += 1) {
      expect(html).toContain(`n${i}`);
    }
    expect(html).not.toContain("n15,");
  });

  it("drops names that land on each other, and keeps them once zoomed in", () => {
    // The pane drew every label it selected, so a cluster's names composited
    // into an unreadable block. The fixture spaces nodes one world unit
    // apart: at zoom 2 a unit is 4px and the names are far wider, at zoom 8
    // it is 256px and they clear each other comfortably.
    const nodes = Array.from({ length: 12 }, (_, i) => makeNode(i));
    const scene = buildBinaryGpuScene({
      nodes,
      edges: [],
      highlightedPath: [],
      selectedNodeId: null,
      includeAllLabels: false,
    });
    const drawnAt = (zoom: number) =>
      renderToStaticMarkup(
        <LabelProbe scene={scene} nodes={nodes} zoom={zoom} />,
      )
        .replace(/^.*data-labels="/, "")
        .replace(/".*$/, "")
        .split(",")
        .filter(Boolean).length;

    expect(drawnAt(2)).toBeLessThan(nodes.length);
    expect(drawnAt(8)).toBe(nodes.length);
    // And zooming in reveals names rather than hitting a fixed ceiling.
    expect(drawnAt(8)).toBeGreaterThan(drawnAt(2));
  });

  it("names the best-connected node when two labels collide", () => {
    // Radius follows whichever metric the graph is SIZED by, so ranking on it
    // drops a hub's name whenever the view is sized by something else. The
    // node holding the graph together is the one that should stay named.
    //
    // n0 and n1 sit one world unit apart, so at zoom 2 only one can be drawn.
    // n0 is the BIGGER dot; n1 is the hub, wired to four far-away nodes.
    const nodes = Array.from({ length: 6 }, (_, i) => makeNode(i));
    // Close enough in size that their labels still land on each other: the
    // anchor hangs below the node, so a much larger dot would separate them
    // vertically and there would be no collision to resolve.
    nodes[0]!.val = 9;
    nodes[1]!.val = 4;
    for (let i = 2; i < 6; i += 1) nodes[i]!.x = 5000 + i;
    const edges = Array.from({ length: 4 }, (_, i) => ({
      id: `e${i}`,
      source: "n1",
      target: `n${i + 2}`,
      relationship_type: "linked",
    }));
    const scene = buildBinaryGpuScene({
      nodes,
      edges,
      highlightedPath: [],
      selectedNodeId: null,
      includeAllLabels: false,
    });
    expect(scene.nodeDegree[1]).toBe(4);
    expect(scene.nodeDegree[0]).toBe(0);
    expect(scene.nodeRadii[0]).toBeGreaterThan(scene.nodeRadii[1]!);

    const drawn = renderToStaticMarkup(
      <LabelProbe scene={scene} nodes={nodes} zoom={2} />,
    )
      .replace(/^.*data-labels="/, "")
      .replace(/".*$/, "")
      .split(",");

    expect(drawn).toContain("n1");
    expect(drawn).not.toContain("n0");
  });

  it("bounds the pinned set, because pinning skips the overlap test", () => {
    // The highlight commands fill interactionNodeIds from arbitrary entity-id
    // lists with no cap of their own, and pinned labels are drawn whatever
    // they overlap -- so unbounded, the bypass becomes the smear it exists to
    // prevent. Bounded, and best-connected first.
    const nodes = Array.from({ length: 200 }, (_, i) => makeNode(i));
    const ids = nodes.map((node) => String(node.id));
    const scene = buildBinaryGpuScene({
      nodes,
      edges: [],
      highlightedPath: [],
      selectedNodeId: null,
      includeAllLabels: false,
      interactionNodeIds: ids,
      highlightedNodeIds: ids,
    });

    // Highlighted as well as interacted, which is how the real commands set
    // them, so these cannot also arrive as ambient candidates -- what is drawn
    // is the pinned set and nothing else.
    const drawn = renderToStaticMarkup(
      <LabelProbe
        scene={scene}
        nodes={nodes}
        zoom={0}
        interactionNodeIds={ids}
        highlightedNodeIds={ids}
      />,
    )
      .replace(/^.*data-labels="/, "")
      .replace(/".*$/, "")
      .split(",")
      .filter(Boolean);

    expect(drawn.length).toBeLessThanOrEqual(PINNED_LABEL_BUDGET);
  });

  it("draws far more labels if measured at a zoom the camera is not at", () => {
    // The failure this pins is not in the declutter, it is in what gets
    // handed to it. Boxes are measured in world units times 2**zoom, so a
    // zoom HIGHER than the camera's makes nodes look further apart than they
    // are, nothing appears to collide, and everything draws -- the original
    // smear, reintroduced by a stale reading.
    //
    // It shipped exactly that way: the canvas passed `viewStateSnapshot`,
    // which only updates on a forced snapshot or while selection chrome is
    // up, so a large graph fitted well below zoom 1 was measured at 1.
    const nodes = Array.from({ length: 60 }, (_, i) => makeNode(i));
    const scene = buildBinaryGpuScene({
      nodes,
      edges: [],
      highlightedPath: [],
      selectedNodeId: null,
      includeAllLabels: false,
    });
    const drawnAt = (zoom: number) =>
      renderToStaticMarkup(<LabelProbe scene={scene} nodes={nodes} zoom={zoom} />)
        .replace(/^.*data-labels="/, "")
        .replace(/".*$/, "")
        .split(",")
        .filter(Boolean).length;

    // The camera is at 0; measuring at 6 is the stale-read failure.
    expect(drawnAt(6)).toBeGreaterThan(drawnAt(0) * 4);
  });

  it("draws nothing when names are switched off", () => {
    // An operator reading shape rather than identity wants the graph without
    // text over it. Off suppresses the candidate build too, not just the
    // layer: there is nothing to rank when nothing is drawn.
    const nodes = Array.from({ length: 20 }, (_, i) => makeNode(i));
    const scene = buildBinaryGpuScene({
      nodes,
      edges: [],
      highlightedPath: [],
      selectedNodeId: "n0",
      interactionNodeIds: ["n0"],
      includeAllLabels: true,
    });

    const html = renderToStaticMarkup(
      <LabelProbe
        scene={scene}
        nodes={nodes}
        zoom={8}
        interactionNodeIds={["n0"]}
        showLabels={false}
      />,
    );

    expect(html).toContain('data-labels=""');
  });

  it("names a large graph even when zoomed all the way out", () => {
    // There used to be a zoom gate: below zoom 1.2 a large graph got no names
    // at all, because before overlap was resolved the only way to stop it
    // painting thousands was to paint none. That withheld exactly the
    // information an operator zooms in looking for. Overlap decides now.
    const nodes = Array.from({ length: 200 }, (_, i) => makeNode(i));
    const scene = buildBinaryGpuScene({
      nodes,
      edges: [],
      highlightedPath: [],
      selectedNodeId: null,
      includeAllLabels: false,
    });

    const drawn = renderToStaticMarkup(
      <LabelProbe scene={scene} nodes={nodes} zoom={-2} />,
    )
      .replace(/^.*data-labels="/, "")
      .replace(/".*$/, "")
      .split(",")
      .filter(Boolean);

    // Some names, and not all of them: zoomed this far out most collide.
    expect(drawn.length).toBeGreaterThan(0);
    expect(drawn.length).toBeLessThan(nodes.length);
  });
});
