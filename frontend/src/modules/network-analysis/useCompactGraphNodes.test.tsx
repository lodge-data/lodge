import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import type { GraphNode } from "./types";
import { useCompactGraphNodes } from "./useCompactGraphNodes";

const nodes: GraphNode[] = [
  {
    id: "connected",
    label: "Connected",
    entity_type: "person",
    mention_count: 1,
    source_document_count: 1,
    metrics: { degree: 2, pagerank: 0, betweenness: 0, community: 0 },
  },
  {
    id: "isolated",
    label: "Isolated",
    entity_type: "person",
    mention_count: 1,
    source_document_count: 1,
    metrics: { degree: 0, pagerank: 0, betweenness: 0, community: 0 },
  },
];

function HiddenNodeProbe({
  showIsolatedNodes,
  alwaysVisibleNodeIds,
  hiddenNodes = new Set(),
}: {
  showIsolatedNodes: boolean;
  alwaysVisibleNodeIds?: ReadonlySet<string>;
  hiddenNodes?: Set<string>;
}) {
  const { hiddenIds, isolatedNodeCount } = useCompactGraphNodes({
    nodes,
    edges: [],
    binaryGraph: null,
    selectedGroupNodeIds: [],
    selectedNodeId: null,
    fullProjectionLoaded: false,
    graphNodeCount: nodes.length,
    focusTunnelMode: "off",
    highlightedPath: [],
    hiddenNodes,
    showIsolatedNodes,
    alwaysVisibleNodeIds,
  });
  return (
    <span>
      {isolatedNodeCount}:{[...hiddenIds].sort().join(",")}
    </span>
  );
}

describe("useCompactGraphNodes", () => {
  it("shows isolated nodes by default", () => {
    expect(
      renderToStaticMarkup(<HiddenNodeProbe showIsolatedNodes={true} />),
    ).toContain(">1:</span>");
  });

  it("hides only zero-degree nodes when isolated nodes are disabled", () => {
    expect(
      renderToStaticMarkup(<HiddenNodeProbe showIsolatedNodes={false} />),
    ).toContain(">1:isolated</span>");
  });

  it("keeps actionable isolated nodes visible", () => {
    expect(
      renderToStaticMarkup(
        <HiddenNodeProbe
          showIsolatedNodes={false}
          alwaysVisibleNodeIds={new Set(["isolated"])}
        />,
      ),
    ).toContain(">1:</span>");
  });

  it("respects explicit filters for actionable nodes", () => {
    expect(
      renderToStaticMarkup(
        <HiddenNodeProbe
          showIsolatedNodes={false}
          alwaysVisibleNodeIds={new Set(["isolated"])}
          hiddenNodes={new Set(["isolated"])}
        />,
      ),
    ).toContain(">1:isolated</span>");
  });
});
