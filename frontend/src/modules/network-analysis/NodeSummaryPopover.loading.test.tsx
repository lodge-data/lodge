// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, describe, expect, it, vi } from "vitest";
import { NodeSummaryPopover } from "./NodeSummaryPopover";
import { forgetEntityDetailReads } from "./entityDetailReads";
import { apiFetch } from "@/api/client";

vi.mock("@/api/client", () => ({ apiFetch: vi.fn() }));

afterEach(() => {
  forgetEntityDetailReads();
  vi.clearAllMocks();
});

describe("public node summary", () => {
  it.each([true, false])("renders public detail without source identifiers (graph node: %s)", async (withNode) => {
    const nodeId = "22222222-2222-4222-8222-222222222222";
    vi.mocked(apiFetch).mockResolvedValue({
      id: nodeId,
      entity_type: "facility",
      canonical_name: "Public facility",
      properties: { status: "Open" },
      aliases: [],
      mention_count: 3,
      context_summary: "",
      metrics: { degree: 1 },
      relationships: [],
    });
    const container = document.createElement("div");
    document.body.append(container);
    const root = createRoot(container);
    Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
    try {
      await act(async () => root.render(
        <NodeSummaryPopover
          nodeId={nodeId}
          x={120}
          y={80}
          projectId="11111111-1111-4111-8111-111111111111"
          node={withNode ? { id: nodeId, label: "Public facility", entity_type: "facility", mention_count: 3,
            source_document_count: 7, metrics: { degree: 1, pagerank: 0, betweenness: 0, community: 0 } } : undefined}
          canOpenDetails={false}
          cardOptions={null}
          onOpenDetails={() => {}}
          onClose={() => {}}
        />,
      ));
      expect(container.textContent).toContain("Public facility");
      expect(container.textContent).toContain("Open");
      if (withNode) {
        expect(container.textContent).toContain("7");
        expect(container.textContent).toContain("sources");
      } else {
        expect(container.textContent).not.toContain("sources");
      }
    } finally {
      await act(async () => root.unmount());
      container.remove();
      Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: false });
    }
  });
});
