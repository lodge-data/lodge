/**
 * The credit the licences require.
 *
 * Two failures, pointing in opposite directions, and both of them ship easily:
 * a style whose sources declare no attribution draws OpenStreetMap data with no
 * credit anywhere, and adding ours unconditionally prints the same credit twice
 * next to the style's own, which reads as a bug and gets deleted by whoever
 * notices.
 */

import { describe, expect, it } from "vitest";

import {
  attributionText,
  missingRequiredAttribution,
  styleAttributions,
  GEO_REQUIRED_ATTRIBUTION,
  OPENFREEMAP_ATTRIBUTION,
  OSM_ATTRIBUTION,
} from "./geoMapAttribution";
import type { GeoStyleDocument } from "./geoMapStyle";

function styleWithAttribution(...attributions: string[]): GeoStyleDocument {
  return {
    version: 8,
    layers: [],
    sources: Object.fromEntries(
      attributions.map((attribution, index) => [
        `source-${index}`,
        { type: "vector", attribution },
      ]),
    ),
  };
}

describe("attributionText", () => {
  it("reduces markup to the words a reader actually sees", () => {
    // Comparison has to happen on the text: our credit and a style's differ in
    // every character of their markup and say the identical thing.
    expect(attributionText(OSM_ATTRIBUTION)).toBe("openstreetmap contributors");
  });
});

describe("styleAttributions", () => {
  it("collects what each source declares", () => {
    expect(
      styleAttributions(styleWithAttribution("(c) OpenStreetMap contributors")),
    ).toEqual(["(c) OpenStreetMap contributors"]);
  });

  it("ignores a source that declares nothing", () => {
    expect(styleAttributions(styleWithAttribution("", "   "))).toEqual([]);
  });
});

describe("missingRequiredAttribution", () => {
  it("supplies both credits for a style whose sources declare none", () => {
    // The case that matters. Without this the map draws OpenStreetMap data
    // with no credit on screen at all, which is outside the licence.
    expect(missingRequiredAttribution(styleWithAttribution(""))).toEqual([
      ...GEO_REQUIRED_ATTRIBUTION,
    ]);
  });

  it("credits nobody for a style carrying no data at all", () => {
    // The unconfigured pane: the whole map is a graticule this repo generates,
    // and crediting OpenStreetMap for it would be a false claim about where
    // the picture came from rather than a licence being honoured.
    expect(
      missingRequiredAttribution({ version: 8, sources: {}, layers: [] }),
    ).toEqual([]);
  });

  it("does not repeat a credit the style already carries", () => {
    const style = styleWithAttribution(
      '<a href="https://www.openstreetmap.org/copyright">OpenStreetMap contributors</a>',
    );
    expect(missingRequiredAttribution(style)).toEqual([
      OPENFREEMAP_ATTRIBUTION,
    ]);
  });

  it("reads several credits packed into one declaration", () => {
    // Sources commonly declare one string carrying both, and an equality test
    // against our own strings would read that as neither.
    const style = styleWithAttribution(
      "&copy; OpenFreeMap &copy; OpenStreetMap contributors",
    );
    expect(missingRequiredAttribution(style)).toEqual([]);
  });
});
