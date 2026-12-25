import { describe, expect, it } from "vitest";

import { buildSingleNodeDragPositionCommit } from "./networkCanvasUndo";

describe("network canvas undo helpers", () => {
  it("builds before and after positions for a single-node drag", () => {
    expect(
      buildSingleNodeDragPositionCommit(
        { id: "node-1", x: 12, y: 8 },
        { x: 5, y: -3 },
      ),
    ).toEqual({
      before: [{ nodeId: "node-1", position: [7, 11] }],
      after: [{ nodeId: "node-1", position: [12, 8] }],
    });
  });

  it("ignores clicks, missing ids, and incomplete positions", () => {
    expect(
      buildSingleNodeDragPositionCommit(
        { id: "node-1", x: 12, y: 8 },
        undefined,
      ),
    ).toBeNull();
    expect(
      buildSingleNodeDragPositionCommit(
        { id: "node-1", x: 12, y: 8 },
        { x: 0, y: 0 },
      ),
    ).toBeNull();
    expect(
      buildSingleNodeDragPositionCommit({ x: 12, y: 8 }, { x: 1, y: 1 }),
    ).toBeNull();
    expect(
      buildSingleNodeDragPositionCommit(
        { id: "node-1", x: 12 },
        { x: 1, y: 1 },
      ),
    ).toBeNull();
  });
});
