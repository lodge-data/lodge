import { describe, expect, it } from "vitest";

import {
  clusteredTypesFromRows,
  entityTypeColorsFromRows,
  normalizeGeoEntityIconName,
} from "./useGeoEntityIcons";

describe("entityTypeColorsFromRows", () => {
  it("reads colors without requiring an icon and ignores malformed values", () => {
    expect([...entityTypeColorsFromRows([
      { name: "facility", color: "#1267ab" },
      { name: "route", color: " #abc ", icon: null },
      { name: "bad", color: "#12zzzz" },
      { name: "empty", color: null },
      null,
    ])]).toEqual([["facility", "#1267ab"], ["route", "#abc"]]);
  });
});

describe("normalizeGeoEntityIconName", () => {
  it("maps the legacy store declaration to Tabler's building-store icon", () => {
    expect(normalizeGeoEntityIconName("store")).toBe("building-store");
  });

  it.each([
    ["warehouse", "building-warehouse"],
    ["boxes", "packages"],
    ["check-square", "square-check"],
    ["play", "player-play"],
  ])("maps the legacy %s declaration to %s", (legacy, current) => {
    expect(normalizeGeoEntityIconName(legacy)).toBe(current);
  });

  it("trims and preserves valid Tabler icon declarations", () => {
    expect(normalizeGeoEntityIconName("  truck-delivery  ")).toBe(
      "truck-delivery",
    );
  });
});

describe("clusteredTypesFromRows", () => {
  it("collects only the types whose binding says cluster", () => {
    expect([
      ...clusteredTypesFromRows([
        { name: "news_item", geo_binding: { render_as: "cluster" } },
        { name: "route_chokepoint", geo_binding: { render_as: "point" } },
        { name: "country", geo_binding: { kind: "lat_lon" } },
      ]),
    ]).toEqual(["news_item"]);
  });

  it("reads an absent or unparseable binding as point", () => {
    // Every binding that predates render_as lands here, so this is the whole
    // installed base: it must mean "draw each one", not "undefined".
    expect(
      clusteredTypesFromRows([
        { name: "a" },
        { name: "b", geo_binding: null },
        { name: "c", geo_binding: { render_as: "clusters" } },
        { name: "d", geo_binding: { render_as: 1 } },
      ]).size,
    ).toBe(0);
  });

  it("does not depend on the type having an icon", () => {
    // The icon walk skips a type with no symbol. Clustering must not: those
    // are different declarations and most types never declare an icon.
    expect([
      ...clusteredTypesFromRows([
        { name: "news_item", geo_binding: { render_as: "cluster" } },
      ]),
    ]).toEqual(["news_item"]);
  });

  it("ignores rows with no usable type name", () => {
    expect(
      clusteredTypesFromRows([
        { geo_binding: { render_as: "cluster" } },
        { name: "", geo_binding: { render_as: "cluster" } },
        null,
      ]).size,
    ).toBe(0);
  });

  it("survives a body that is not a list", () => {
    expect(clusteredTypesFromRows(undefined).size).toBe(0);
    expect(clusteredTypesFromRows({ detail: "forbidden" }).size).toBe(0);
  });
});
