import { expect, it } from "vitest";
import { MAP_THEMES, themedDocument } from "./geoCartography";

const document = {
  version: 8,
  sources: { local: { type: "vector", url: "/tiles", attribution: "Local survey" } },
  glyphs: "/fonts/{fontstack}/{range}.pbf",
  layers: [{ id: "road", type: "line", source: "local", "source-layer": "transportation" }],
};

it.each(MAP_THEMES)("keeps the approved sources and fonts for %s", (style) => {
  const result = themedDocument(document, style);
  expect(result.sources).toBe(document.sources);
  expect(result.glyphs).toBe(document.glyphs);
  expect(result.layers.some((l) => l.id === "streets")).toBe(true);
  expect(result.layers.every((l) => !l.source || l.source === "local")).toBe(true);
  expect(JSON.stringify(result)).not.toContain("https:");
  expect(themedDocument({ ...document, glyphs: undefined }, style).layers
    .some((l) => l.type === "symbol")).toBe(false);
});

it("preserves custom provider styles and unsupported tile schemas", () => {
  expect(themedDocument(document, "dark")).toBe(document);
  const other = {...document, layers: []};
  expect(themedDocument(other, "lodge:carbon")).toBe(other);
});
