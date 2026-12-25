/**
 * The credit a self-hosted 3D tile set declares for itself.
 *
 * Two failures point in opposite directions here, and the module has to avoid
 * both. Losing a declared credit while the geometry is drawn breaks whatever
 * terms the set was licensed under; INVENTING one asserts a provenance that is
 * not true, which is worse, because a customer's own plant model belongs to
 * nobody but them and a map claiming otherwise is simply wrong.
 */

import { describe, expect, it } from "vitest";

import {
  addTilesetCredits,
  parseTilesetCopyright,
  tiles3dAttribution,
} from "./geoTiles3dAttribution";

describe("tiles3dAttribution", () => {
  it("shows a declared owner for as long as their geometry is drawn", () => {
    // The whole point of taking the caller's own "is there a layer" answer:
    // the credit cannot be lost while the geometry it belongs to is on screen.
    expect(tiles3dAttribution(true, ["City of Madison"])).toContain(
      "City of Madison",
    );
  });

  it("credits nobody for a set that claims no owner", () => {
    // The ordinary case for a customer's own CAD export. A hard-coded credit
    // here would be the map asserting a provenance that is not true -- this
    // path used to carry two, from when the buildings came from a hosted
    // global set, and they were wrong the moment the provider changed.
    expect(tiles3dAttribution(true)).toBeNull();
    expect(tiles3dAttribution(true, [])).toBeNull();
  });

  it("says nothing when there is no layer to credit", () => {
    // A credit for geometry that is not on screen is a claim about the map
    // that is no longer true.
    expect(tiles3dAttribution(false, ["City of Madison"])).toBeNull();
  });

  it("joins several owners of one set", () => {
    expect(tiles3dAttribution(true, ["City of Madison", "Contractor"])).toBe(
      "City of Madison · Contractor",
    );
  });

  it("does not print one owner twice in two spellings", () => {
    // Two tiles of one set commonly declare the same owner with and without a
    // copyright marker. Two near-identical credits side by side read as a bug
    // and get deleted by whoever notices.
    const line = tiles3dAttribution(true, [
      "© City of Madison",
      "(C) City of Madison",
    ]);
    expect(line?.match(/madison/gi)).toHaveLength(1);
  });
});

describe("parseTilesetCopyright", () => {
  it("splits the separator the format actually uses", () => {
    expect(parseTilesetCopyright("City of Madison;Airbus;Maxar")).toEqual([
      "City of Madison",
      "Airbus",
      "Maxar",
    ]);
  });

  it("ignores anything that is not a string", () => {
    // A tileset is remote data. A number, an object or a missing field must
    // yield no credit rather than "[object Object]" drawn over the map.
    expect(parseTilesetCopyright(undefined)).toEqual([]);
    expect(parseTilesetCopyright({ copyright: "x" })).toEqual([]);
    expect(parseTilesetCopyright(42)).toEqual([]);
  });

  it("drops blanks and repeats", () => {
    expect(parseTilesetCopyright("Madison;;  ;Madison")).toEqual(["Madison"]);
  });

  it("bounds one runaway credit rather than letting it cross the pane", () => {
    const long = "x".repeat(400);
    expect(parseTilesetCopyright(long)[0].length).toBeLessThanOrEqual(120);
  });
});

describe("addTilesetCredits", () => {
  it("returns the SAME array when a tile declares nothing new", () => {
    // This runs once per loaded tile across a whole site. A fresh array each
    // time would re-render the pane on every tile, because React bails out on
    // reference equality and on nothing else.
    const existing = ["City of Madison"];
    expect(addTilesetCredits(existing, undefined)).toBe(existing);
    expect(addTilesetCredits(existing, "City of Madison")).toBe(existing);
  });

  it("appends a genuinely new credit", () => {
    expect(addTilesetCredits(["City of Madison"], "Contractor")).toEqual([
      "City of Madison",
      "Contractor",
    ]);
  });
});
