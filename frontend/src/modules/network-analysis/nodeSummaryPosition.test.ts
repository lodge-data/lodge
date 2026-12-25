import { describe, expect, it } from "vitest";

import {
  clampNodeSummaryPosition,
  nodeSummaryPosition,
  nodeSummarySizeLimits,
} from "./nodeSummaryPosition";

const PANE = { left: 160, top: 130, right: 825, bottom: 712 };

describe("nodeSummaryPosition", () => {
  it("flips left before crossing an adjacent inspector", () => {
    expect(
      nodeSummaryPosition(
        { x: 700, y: 300 },
        { width: 256, height: 260 },
        PANE,
      ),
    ).toEqual({ left: 432, top: 312 });
  });

  it("clamps oversized cards to the pane's top-left margin", () => {
    expect(
      nodeSummaryPosition(
        { x: 170, y: 140 },
        { width: 700, height: 620 },
        PANE,
      ),
    ).toEqual({ left: 168, top: 138 });
  });

  it("caps the card to a narrow embedded pane instead of the viewport", () => {
    const narrowPane = { left: 900, top: 180, right: 1130, bottom: 620 };

    expect(nodeSummarySizeLimits(narrowPane)).toEqual({
      maxWidth: 214,
      maxHeight: 424,
    });
    expect(
      nodeSummaryPosition(
        { x: 1080, y: 580 },
        { width: 214, height: 424 },
        narrowPane,
      ),
    ).toEqual({ left: 908, top: 188 });
  });
});

describe("clampNodeSummaryPosition", () => {
  const SIZE = { width: 256, height: 260 };

  it("keeps a dragged card where the operator put it inside the pane", () => {
    expect(clampNodeSummaryPosition({ left: 300, top: 200 }, SIZE, PANE)).toEqual(
      { left: 300, top: 200 },
    );
  });

  it("stops a card dragged past an edge with the whole card in the pane", () => {
    expect(clampNodeSummaryPosition({ left: 900, top: 900 }, SIZE, PANE)).toEqual(
      { left: 825 - 8 - 256, top: 712 - 8 - 260 },
    );
    expect(clampNodeSummaryPosition({ left: -50, top: 0 }, SIZE, PANE)).toEqual({
      left: 168,
      top: 138,
    });
  });

  it("pins a card larger than the pane to the top-left, header reachable", () => {
    expect(
      clampNodeSummaryPosition(
        { left: 500, top: 500 },
        { width: 700, height: 620 },
        PANE,
      ),
    ).toEqual({ left: 168, top: 138 });
  });
});
