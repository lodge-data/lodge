import { describe, expect, it } from "vitest";
import {
  networkGridClass,
  networkGridItemClass,
  networkPanelDefaults,
} from "@/modules/network-analysis/networkSurfaceLayout";

describe("network surface layout helpers", () => {
  it("keeps three graph panes in a readable two-column layout", () => {
    expect(networkGridClass(3)).toBe("grid-cols-2 grid-rows-2");
    expect(networkGridItemClass(3, 0)).toBe("row-span-2");
    expect(networkGridItemClass(3, 1)).toBe("");
  });

  it("gives the canvas the full width until a selection opens the detail rail", () => {
    expect(networkPanelDefaults()).toEqual({
      gridSize: "100%",
      detailSize: "32%",
    });
  });
});
