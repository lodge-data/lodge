import { describe, expect, it } from "vitest";

import {
  buildBinaryGraphParams,
  buildBinaryIdsGraphParams,
  buildBinaryOverviewGraphParams,
  buildGeoBinaryGraphParams,
} from "./networkGraphParams";
import { DEFAULT_FILTERS } from "./useNetworkData";

const BBOX = { minX: -100, minY: 40, maxX: -80, maxY: 50 };

describe("colour property in the graph request", () => {
  it("bounds the default relational request", () => {
    const withoutProperty = buildBinaryGraphParams(
      "project",
      DEFAULT_FILTERS,
    ).toString();

    expect(
      buildBinaryGraphParams("project", DEFAULT_FILTERS, null).toString(),
    ).toBe(withoutProperty);
    expect(
      buildBinaryGraphParams("project", DEFAULT_FILTERS, undefined).toString(),
    ).toBe(withoutProperty);
    expect(withoutProperty).not.toContain("color_property");
    const params = new URLSearchParams(withoutProperty);
    expect(params.get("max_nodes")).toBe("100000");
    expect(params.get("max_edges")).toBe("200000");
  });

  it("leaves the default geographic request byte-identical", () => {
    const withoutProperty = buildGeoBinaryGraphParams(
      "project",
      DEFAULT_FILTERS,
      BBOX,
    ).toString();

    expect(
      buildGeoBinaryGraphParams(
        "project",
        DEFAULT_FILTERS,
        BBOX,
        null,
      ).toString(),
    ).toBe(withoutProperty);
    expect(withoutProperty).not.toContain("color_property");
  });

  it("names the chosen property in both spaces", () => {
    expect(
      buildBinaryGraphParams("project", DEFAULT_FILTERS, "tier").get(
        "color_property",
      ),
    ).toBe("tier");
    expect(
      buildGeoBinaryGraphParams(
        "project",
        DEFAULT_FILTERS,
        BBOX,
        "capacity_units",
      ).get("color_property"),
    ).toBe("capacity_units");
  });

  it("keeps the overview and id-map shapes free of it", () => {
    // Their nodes are aggregates and id rows, so there is no per-entity value
    // to pack and no reason to fork their cache entries.
    expect(
      buildBinaryOverviewGraphParams("project", DEFAULT_FILTERS).has(
        "color_property",
      ),
    ).toBe(false);
    expect(
      buildBinaryIdsGraphParams("project", DEFAULT_FILTERS).has(
        "color_property",
      ),
    ).toBe(false);
    for (const params of [
      buildBinaryOverviewGraphParams("project", DEFAULT_FILTERS),
      buildBinaryIdsGraphParams("project", DEFAULT_FILTERS),
    ]) {
      expect(params.has("max_nodes")).toBe(false);
      expect(params.has("max_edges")).toBe(false);
    }
  });
});

describe("filters in the geographic window request", () => {
  it("sends entity, relationship and property filters", () => {
    const params = buildGeoBinaryGraphParams(
      "project",
      {
        ...DEFAULT_FILTERS,
        entity_types: ["athlete"],
        relationship_types: ["rostered_for"],
        property_filters: {
          class_year: { kind: "multi", values: ["Fr.", "So."] },
        },
      },
      BBOX,
    );
    expect(params.getAll("entity_types")).toEqual(["athlete"]);
    expect(params.getAll("relationship_types")).toEqual(["rostered_for"]);
    expect(params.getAll("prop")).toEqual(["class_year:in:Fr.,So."]);
  });

  it("leaves the unfiltered geographic request byte-identical", () => {
    const params = buildGeoBinaryGraphParams(
      "project",
      DEFAULT_FILTERS,
      BBOX,
    ).toString();
    expect(params).not.toContain("entity_types");
    expect(params).not.toContain("prop");
  });
});
