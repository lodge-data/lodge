import { describe, expect, it } from "vitest";

import { geoRouteStatePresentation } from "./useGeoCourseOfActions";

describe("geoRouteStatePresentation", () => {
  it("uses the declared color for the selected object's operational state", () => {
    const cleared: [number, number, number, number] = [22, 133, 91, 255];

    expect(
      geoRouteStatePresentation(
        "shipment-1",
        {
          "shipment-1": {
            entity_type: "shipment",
            state: "cleared",
            dwell_band: "fresh",
          },
        },
        [{
          entity_type: "shipment",
          state: "cleared",
          display_name: "Cleared",
          color: "#16855b",
          palette_index: 2,
          count: 1,
          undeclared: false,
        }],
        {
          colorFor: (entityType, state) =>
            entityType === "shipment" && state === "cleared" ? cleared : null,
          colorForRow: () => cleared,
        },
      ),
    ).toEqual({ color: cleared, label: "Cleared" });
  });

  it("does not invent a color without a selected entity state", () => {
    expect(geoRouteStatePresentation("shipment-1", {}, [])).toBeNull();
  });
});
