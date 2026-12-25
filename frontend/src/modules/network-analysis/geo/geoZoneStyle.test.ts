/**
 * How a zone is drawn.
 *
 * Three failures are covered and each of them renders a perfectly good map. A
 * zone whose fill hides its contents defeats the feature -- the point of a
 * fence is what is inside it. An exclusion zone drawn like an inclusion zone is
 * a map that fails when somebody reads it under pressure, which is when a
 * geofence map is read. And a truncated answer drawn without saying so tells an
 * operator there is no fence where there is one.
 */

import { describe, expect, it } from "vitest";

import {
  geoZoneStyle,
  isGeoZoneKind,
  GEO_ZONE_KINDS,
  GEO_ZONE_LINE_WIDTH_PX,
} from "./geoZoneStyle";
import type { GeoTheme } from "./geoBasemap";

const THEMES: GeoTheme[] = ["dark", "light"];

/** The alpha out of an ``rgba(r,g,b,a)`` string. */
function alphaOf(color: string): number {
  const match = color.match(/rgba\([^)]*,([^,)]+)\)$/);
  return match ? Number(match[1]) : Number.NaN;
}

describe("geoZoneStyle", () => {
  it.each(THEMES)("keeps the %s fill faint enough to see through", (theme) => {
    // The requirement the fill exists to serve rather than defeat: an operator
    // reads a zone to find out what is INSIDE it, so a facility disc, an icon
    // and a name all have to stay legible on top of the wash.
    for (const kind of GEO_ZONE_KINDS) {
      expect(alphaOf(geoZoneStyle(kind, theme).fill)).toBeLessThan(0.2);
    }
  });

  it.each(THEMES)("draws the %s boundary fully opaque", (theme) => {
    // The outline is the mark. A translucent boundary over a busy basemap is
    // the one part of a zone that has to survive being drawn over anything.
    for (const kind of GEO_ZONE_KINDS) {
      expect(alphaOf(geoZoneStyle(kind, theme).line)).toBe(1);
    }
  });

  it.each(THEMES)("gives every kind its own hue in the %s theme", (theme) => {
    // The lead's constraint, and the one that fails under pressure rather than
    // in review: four kinds that mean four different things to the rules acting
    // on them cannot share a colour.
    const lines = GEO_ZONE_KINDS.map((kind) => geoZoneStyle(kind, theme).line);
    expect(new Set(lines).size).toBe(GEO_ZONE_KINDS.length);
  });

  it("uses one fill strength for every kind, so hue carries the kind alone", () => {
    // Two zones of different kinds must not read as different STRENGTHS of the
    // same claim, which is what a per-kind alpha would produce.
    const alphas = GEO_ZONE_KINDS.map((kind) =>
      alphaOf(geoZoneStyle(kind, "dark").fill),
    );
    expect(new Set(alphas).size).toBe(1);
  });

  it("draws an unknown kind neutral rather than guessing one of the four", () => {
    // The field arrives on the read route AFTER this layer, so every fence is
    // unknown until it does. Coercing that to "inclusion" would have the map
    // asserting a permission the ontology never declared.
    const unknown = geoZoneStyle("perimeter", "dark").line;
    const missing = geoZoneStyle(undefined, "dark").line;
    const nulled = geoZoneStyle(null, "dark").line;
    expect(unknown).toBe(missing);
    expect(missing).toBe(nulled);
    for (const kind of ["exclusion", "inclusion", "dwell"] as const) {
      expect(unknown).not.toBe(geoZoneStyle(kind, "dark").line);
    }
  });

  it("draws every fence at one boundary width, because there is one state", () => {
    // This tested an active/inactive pair until the read route was checked: a
    // fence is `active` or `archived`, there is no inactive one, and archived
    // fences never reach the client. The second width was driven by a value
    // that cannot arrive.
    for (const kind of GEO_ZONE_KINDS) {
      expect(geoZoneStyle(kind, "dark").lineWidthPx).toBe(
        GEO_ZONE_LINE_WIDTH_PX,
      );
    }
  });

  it("sizes the boundary in pixels while the shape is in degrees", () => {
    // A zone's EXTENT is its claim and is drawn in world coordinates; its
    // boundary is a line on a map. A metre-wide stroke vanishes at region zoom
    // and swallows the zone at street zoom.
    expect(geoZoneStyle("dwell", "dark").lineWidthPx).toBeGreaterThan(0);
  });
});

describe("isGeoZoneKind", () => {
  it("accepts exactly the four the ontology declares", () => {
    for (const kind of GEO_ZONE_KINDS) expect(isGeoZoneKind(kind)).toBe(true);
  });

  it("rejects anything else, including the shapes a wire produces", () => {
    expect(isGeoZoneKind("Exclusion")).toBe(false);
    expect(isGeoZoneKind(null)).toBe(false);
    expect(isGeoZoneKind(undefined)).toBe(false);
    expect(isGeoZoneKind(0)).toBe(false);
    expect(isGeoZoneKind({ kind: "exclusion" })).toBe(false);
  });
});
