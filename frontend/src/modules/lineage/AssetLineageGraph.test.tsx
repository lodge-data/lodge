import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { LineageResponse } from "./api";
import { AssetLineageGraph } from "./AssetLineageGraph";
import type { LineageRFNode } from "./AssetLineageGraphModel";

const harness = vi.hoisted(() => ({
  onNodeDoubleClick: undefined as
    | ((event: MouseEvent, node: LineageRFNode) => void)
    | undefined,
  nodes: [] as LineageRFNode[],
  open: vi.fn(),
}));

vi.mock("@xyflow/react", async (loadOriginal) => {
  const original = await loadOriginal<typeof import("@xyflow/react")>();
  return {
    ...original,
    ReactFlow: ({
      nodes,
      onNodeDoubleClick,
    }: {
      nodes: LineageRFNode[];
      onNodeDoubleClick?: (event: MouseEvent, node: LineageRFNode) => void;
    }) => {
      harness.nodes = nodes;
      harness.onNodeDoubleClick = onNodeDoubleClick;
      return <div data-testid="react-flow" />;
    },
  };
});

vi.mock("@/lib/i18n", async (loadOriginal) => {
  const original = await loadOriginal<typeof import("@/lib/i18n")>();
  return {
    ...original,
    useI18n: () => ({ t: (value: string) => value }),
  };
});

function lineage(accessible = true): LineageResponse {
  return {
    origin: {
      kind: "entity",
      id: "entity-1",
      depth: 0,
      project_id: "owning-project",
      accessible,
      avatar_url: null,
      name: "Current Entity",
    },
    nodes: [],
    edges: [],
  };
}

function renderGraph(accessible = true) {
  const response = lineage(accessible);
  renderToStaticMarkup(
    <AssetLineageGraph
      originKind="entity"
      originId="entity-1"
      upstream={response}
      downstream={response}
    />,
  );
}

describe("AssetLineageGraph node navigation", () => {
  beforeEach(() => {
    harness.open.mockReset();
    harness.nodes = [];
    harness.onNodeDoubleClick = undefined;
    vi.stubGlobal("window", { open: harness.open });
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("opens an accessible node's info page in a new tab on double click", () => {
    renderGraph();

    harness.onNodeDoubleClick?.({} as MouseEvent, harness.nodes[0]!);

    expect(harness.open).toHaveBeenCalledWith(
      "/projects/owning-project/entities/entity-1",
      "_blank",
      "noopener,noreferrer",
    );
  });

  it("does not expose a restricted node through double-click navigation", () => {
    renderGraph(false);

    harness.onNodeDoubleClick?.({} as MouseEvent, harness.nodes[0]!);

    expect(harness.open).not.toHaveBeenCalled();
  });
});
