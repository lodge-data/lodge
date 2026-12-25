import { describe, expect, it } from "vitest";

import { assignSourceNumbers } from "../src/modules/lineage/useAssetCitations";
import type { Citation } from "../src/modules/lineage/api";

function citation(overrides: Partial<Citation>): Citation {
  return {
    edge_id: "edge-1",
    direction: "incoming",
    other_kind: "document",
    other_id: "00000000-0000-0000-0000-000000000001",
    other_name: "Source",
    accessible: true,
    edge_type: "cites",
    locator: null,
    target_locator: null,
    emitter_kind: "agent",
    model_id: null,
    conversation_id: null,
    created_by: null,
    ...overrides,
  };
}

describe("assignSourceNumbers", () => {
  it("returns an empty map for an empty input", () => {
    const result = assignSourceNumbers([]);
    expect(result.size).toBe(0);
  });

  it("assigns 1-based numbers in first-encounter order", () => {
    const a = citation({
      edge_id: "edge-a",
      other_id: "00000000-0000-0000-0000-00000000000a",
    });
    const b = citation({
      edge_id: "edge-b",
      other_id: "00000000-0000-0000-0000-00000000000b",
    });
    const result = assignSourceNumbers([a, b]);
    expect(result.get("edge-a")).toBe(1);
    expect(result.get("edge-b")).toBe(2);
  });

  it("gives two citations of the same source the same number", () => {
    const first = citation({
      edge_id: "edge-1",
      other_kind: "document",
      other_id: "00000000-0000-0000-0000-00000000000a",
    });
    const second = citation({
      edge_id: "edge-2",
      other_kind: "document",
      other_id: "00000000-0000-0000-0000-00000000000a",
    });
    const result = assignSourceNumbers([first, second]);
    expect(result.get("edge-1")).toBe(1);
    expect(result.get("edge-2")).toBe(1);
  });

  it("treats same id with different kinds as different sources", () => {
    const sharedId = "00000000-0000-0000-0000-00000000000a";
    const asDocument = citation({
      edge_id: "edge-doc",
      other_kind: "document",
      other_id: sharedId,
    });
    const asEntity = citation({
      edge_id: "edge-ent",
      other_kind: "entity",
      other_id: sharedId,
    });
    const result = assignSourceNumbers([asDocument, asEntity]);
    expect(result.get("edge-doc")).toBe(1);
    expect(result.get("edge-ent")).toBe(2);
  });

  it("reuses the source's number when it reappears later in the list", () => {
    // Reading order: A, B, A — the third citation gets [1], not [3].
    const a1 = citation({
      edge_id: "edge-a1",
      other_id: "00000000-0000-0000-0000-00000000000a",
    });
    const b = citation({
      edge_id: "edge-b",
      other_id: "00000000-0000-0000-0000-00000000000b",
    });
    const a2 = citation({
      edge_id: "edge-a2",
      other_id: "00000000-0000-0000-0000-00000000000a",
    });
    const result = assignSourceNumbers([a1, b, a2]);
    expect(result.get("edge-a1")).toBe(1);
    expect(result.get("edge-b")).toBe(2);
    expect(result.get("edge-a2")).toBe(1);
  });

  it("respects caller-supplied ordering for first-encounter numbering", () => {
    // Reverse the previous input: B, A, A — now B gets [1], A gets [2].
    const a1 = citation({
      edge_id: "edge-a1",
      other_id: "00000000-0000-0000-0000-00000000000a",
    });
    const b = citation({
      edge_id: "edge-b",
      other_id: "00000000-0000-0000-0000-00000000000b",
    });
    const a2 = citation({
      edge_id: "edge-a2",
      other_id: "00000000-0000-0000-0000-00000000000a",
    });
    const result = assignSourceNumbers([b, a1, a2]);
    expect(result.get("edge-b")).toBe(1);
    expect(result.get("edge-a1")).toBe(2);
    expect(result.get("edge-a2")).toBe(2);
  });
});
