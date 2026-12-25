/**
 * A state's colour must not depend on the viewport.
 *
 * This is the property the whole design turns on. The pane's existing
 * ``color_property`` dictionary is window-local -- its values and counts are
 * over whichever nodes the current artifact carries -- which is fine for an
 * ad-hoc property and fatal for a state: pan the map and ``stuck`` changes
 * colour. So a state's colour comes from its DECLARATION, and these pin that
 * it survives a window that saw a different subset in a different order.
 */

import { describe, expect, it } from "vitest";

import { paletteColorAt } from "../nodeColorSource";
import {
  buildObjectStateColors,
  dwellRim,
  DWELL_RIMS,
  objectStateKey,
} from "./geoObjectStateColors";
import {
  geoObjectStateKey,
  type GeoObjectStateLegendRow,
} from "./useGeoObjectStates";

function row(
  overrides: Partial<GeoObjectStateLegendRow> = {},
): GeoObjectStateLegendRow {
  return {
    entity_type: "facility",
    state: "in_transit",
    display_name: "In transit",
    color: null,
    palette_index: 1,
    count: 4,
    undeclared: false,
    ...overrides,
  };
}

describe("buildObjectStateColors", () => {
  it("gives a state the same colour whatever else the window contained", () => {
    // The invariant. Two viewports that saw different states, in a different
    // order, with different counts, must agree about ``in_transit``.
    const wide = buildObjectStateColors([
      row({ state: "staged", palette_index: 0, count: 90 }),
      row({ state: "in_transit", palette_index: 1, count: 12 }),
      row({ state: "delivered", palette_index: 3, count: 40 }),
    ]);
    const narrow = buildObjectStateColors([
      row({ state: "in_transit", palette_index: 1, count: 2 }),
    ]);

    expect(narrow.colorFor("facility", "in_transit")).toEqual(
      wide.colorFor("facility", "in_transit"),
    );
  });

  it("prefers a declared hex over the palette", () => {
    const colors = buildObjectStateColors([
      row({ color: "#f97316", palette_index: 1 }),
    ]);
    expect(colors.colorFor("facility", "in_transit")).toEqual([
      249, 115, 22, 255,
    ]);
  });

  it("falls back to the palette index when no hex is declared", () => {
    const colors = buildObjectStateColors([row({ color: null, palette_index: 2 })]);
    expect(colors.colorFor("facility", "in_transit")).toEqual(paletteColorAt(2));
  });

  it("namespaces states by entity type", () => {
    // Two types may both declare ``active``, mean different things by it, and
    // have declared it at different positions in their own lists.
    const colors = buildObjectStateColors([
      row({ entity_type: "facility", state: "active", palette_index: 0 }),
      row({ entity_type: "vehicle", state: "active", palette_index: 3 }),
    ]);

    expect(colors.colorFor("facility", "active")).toEqual(paletteColorAt(0));
    expect(colors.colorFor("vehicle", "active")).toEqual(paletteColorAt(3));
  });

  it("returns null for a state the legend never mentioned", () => {
    // The caller draws the type colour instead. Inventing one here would make
    // an unknown state indistinguishable from a known one.
    const colors = buildObjectStateColors([row()]);
    expect(colors.colorFor("facility", "never_seen")).toBeNull();
  });

  it("resolves a legend row exactly the way the canvas resolves a node", () => {
    // The agreement that stops a swatch from being a second derivation. If
    // these two ever diverge the legend starts lying about the map.
    const declared = row({ color: "#22c55e" });
    const palette = row({ state: "at_dock", color: null, palette_index: 5 });
    const colors = buildObjectStateColors([declared, palette]);

    expect(colors.colorForRow(declared)).toEqual(
      colors.colorFor(declared.entity_type, declared.state),
    );
    expect(colors.colorForRow(palette)).toEqual(
      colors.colorFor(palette.entity_type, palette.state),
    );
  });

  it("falls back to the palette for a malformed hex", () => {
    // Better a wrong-but-visible colour than an invisible node.
    const colors = buildObjectStateColors([
      row({ color: "not-a-colour", palette_index: 2 }),
    ]);
    expect(colors.colorFor("facility", "in_transit")).toEqual(paletteColorAt(2));
  });
});

describe("dwellRim", () => {
  it("thickens monotonically along the band order", () => {
    // The reading has to be monotonic or "more rim = longer" is not learnable.
    const widths = ["fresh", "steady", "stale", "stuck"].map(
      (band) => dwellRim(band).widthScale,
    );
    expect(widths).toEqual([...widths].sort((a, b) => a - b));
    expect(new Set(widths).size).toBe(widths.length);
  });

  it("leaves the ordinary rim colour on the calm bands", () => {
    // Most objects are fresh or steady most of the time. A map where every
    // node shouts is a map where nothing does.
    expect(dwellRim("fresh").color).toBeNull();
    expect(dwellRim("steady").color).toBeNull();
    expect(dwellRim("stale").color).not.toBeNull();
    expect(dwellRim("stuck").color).not.toBeNull();
  });

  it("falls back to the ordinary rim for a band this build has not heard of", () => {
    // A server that grows a fifth band must not blank the rim of every node
    // carrying it.
    expect(dwellRim("glacial")).toBe(DWELL_RIMS.fresh);
    expect(dwellRim(null)).toBe(DWELL_RIMS.fresh);
    expect(dwellRim(undefined)).toBe(DWELL_RIMS.fresh);
  });
});

describe("objectStateKey", () => {
  it("keeps two types' identically-named states apart", () => {
    expect(objectStateKey("facility", "active")).not.toBe(
      objectStateKey("vehicle", "active"),
    );
  });
});

describe("geoObjectStateKey", () => {
  const ids = ["a1", "b2", "c3"];

  it("does not depend on the order the ids arrive in", () => {
    // A pan that reshuffles the same nodes must not refetch. This is the
    // whole reason the fold is XOR rather than a running hash.
    expect(geoObjectStateKey("p", ids)).toBe(
      geoObjectStateKey("p", [...ids].reverse()),
    );
  });

  it("changes when the set changes", () => {
    expect(geoObjectStateKey("p", ids)).not.toBe(
      geoObjectStateKey("p", [...ids, "d4"]),
    );
    expect(geoObjectStateKey("p", ids)).not.toBe(
      geoObjectStateKey("p", ["a1", "b2", "zz"]),
    );
  });

  it("changes when the project changes", () => {
    // Otherwise one project's states could be served to another's map.
    expect(geoObjectStateKey("p", ids)).not.toBe(geoObjectStateKey("q", ids));
  });

  it("carries the count, so a fold collision alone cannot serve the wrong set", () => {
    expect(geoObjectStateKey("p", ids)).toContain(":3:");
  });
});
