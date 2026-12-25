import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

import { GeoBindingEditor } from "./GeoBindingEditor";
import { PropertyListEditor } from "./PropertyListEditor";
import {
  cleanProperties,
  geoBindingPayload,
  normalizeGeoBinding,
  normalizeProperties,
  undecidedProperties,
} from "./schemaApi";

describe("property kinds in the type editor", () => {
  it("shows static, time-varying and geometry badges and the whole-number switch", () => {
    const markup = renderToStaticMarkup(
      <PropertyListEditor
        forEntityType
        onChange={vi.fn()}
        savedNames={new Set(["name", "location", "footprint", "age"])}
        properties={[
          { name: "name", type: "string" },
          { name: "location", type: "string", temporal: true },
          { name: "footprint", type: "geometry" },
          { name: "age", type: "number", integer: true },
        ]}
      />,
    );
    expect(markup).toContain('data-kind="static"');
    expect(markup).toContain('data-kind="time-varying"');
    expect(markup).toContain('data-kind="geometry"');
    expect(markup).toMatch(/data-testid="property-integer"[^>]*checked=""/);
  });

  it("shows neither for relationship properties", () => {
    const markup = renderToStaticMarkup(
      <PropertyListEditor onChange={vi.fn()} properties={[{ name: "role", type: "number" }]} />,
    );
    expect(markup).not.toContain("property-kind-badge");
    expect(markup).not.toContain("property-integer");
  });

  it("keeps temporal and integer flags through a save round trip", () => {
    expect(
      cleanProperties([
        { name: "location", type: "string", temporal: true },
        { name: "footprint", type: "geometry", temporal: true },
        { name: "age", type: "number", integer: true },
        { name: "label", type: "string", integer: true },
      ]),
    ).toEqual([
      { name: "location", type: "string", required: false, temporal: true },
      { name: "footprint", type: "geometry", required: false },
      { name: "age", type: "number", required: false, integer: true },
      { name: "label", type: "string", required: false },
    ]);
  });

  it("sends each property's temporal decision exactly as made", () => {
    expect(
      cleanProperties([
        { name: "hometown", type: "string" },
        { name: "birthplace", type: "string", temporal: false },
        { name: "status", type: "string", temporal: true },
      ]),
    ).toEqual([
      // Loaded without the flag and unchanged: not rewritten.
      { name: "hometown", type: "string", required: false },
      { name: "birthplace", type: "string", required: false, temporal: false },
      { name: "status", type: "string", required: false, temporal: true },
    ]);
  });

  it("lists new properties that have not said whether they change over time", () => {
    expect(
      undecidedProperties(
        [
          { name: "hometown", type: "string" },
          { name: "roster_term", type: "string" },
          { name: "birthplace", type: "string", temporal: false },
          { name: "footprint", type: "geometry" },
          { name: "lat", type: "number" },
          { name: "  ", type: "string" },
        ],
        new Set(["hometown"]),
        new Set(["lat"]),
      ),
    ).toEqual(["roster_term"]);
  });

  it("keeps an explicit static decision through load and save", () => {
    expect(
      cleanProperties(
        normalizeProperties([{ name: "hometown", type: "string", temporal: false }]),
      ),
    ).toEqual([{ name: "hometown", type: "string", required: false, temporal: false }]);
  });

  it("asks a new property to decide instead of defaulting it to static", () => {
    const markup = renderToStaticMarkup(
      <PropertyListEditor
        forEntityType
        onChange={vi.fn()}
        savedNames={new Set(["hometown"])}
        properties={[
          { name: "hometown", type: "string" },
          { name: "roster_term", type: "string" },
        ]}
      />,
    );
    expect(markup.match(/data-kind="undecided"/g)).toHaveLength(1);
    expect(markup.match(/data-kind="static"/g)).toHaveLength(1);
    expect(markup).toContain("decide…");
  });
});

describe("geo binding positions", () => {
  const properties = [
    { name: "lat", type: "number" },
    { name: "lon", type: "number" },
  ];
  const render = (temporal: boolean) =>
    renderToStaticMarkup(
      <GeoBindingEditor
        properties={properties}
        value={{ kind: "lat_lon", lat_property: "lat", lon_property: "lon", temporal }}
        onChange={vi.fn()}
        report={null}
        reportLoading={false}
        reportError={null}
        showReport={false}
      />,
    );

  it("says which properties hold position and whether positions are dated", () => {
    const dated = render(true);
    expect(dated).toContain("Position comes from lat and lon. Positions are dated");
    expect(dated).toMatch(/data-testid="geo-binding-temporal"[^>]*checked=""/);
    expect(render(false)).toContain("One current position, replaced by each write.");
  });

  it("round-trips the temporal flag", () => {
    const binding = normalizeGeoBinding({
      kind: "lat_lon",
      lat_property: "lat",
      lon_property: "lon",
      temporal: true,
    });
    expect(geoBindingPayload(binding)).toEqual({
      kind: "lat_lon",
      lat_property: "lat",
      lon_property: "lon",
      temporal: true,
    });
  });
});
