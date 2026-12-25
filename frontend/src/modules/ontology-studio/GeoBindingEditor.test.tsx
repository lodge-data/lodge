import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

import { GeoBindingEditor } from "./GeoBindingEditor";
import type { OntologyProperty } from "./schemaApi";
import type { GeoPlacementTypeReport } from "@/modules/network-analysis/geo/region/regionSelectApi";

const PROPERTIES: OntologyProperty[] = [
  { name: "latitude", type: "number" },
  { name: "longitude", type: "number" },
  { name: "footprint", type: "geometry" },
  { name: "address", type: "string" },
];

function render(overrides: Partial<Parameters<typeof GeoBindingEditor>[0]> = {}) {
  return renderToStaticMarkup(
    <GeoBindingEditor
      properties={PROPERTIES}
      value={{}}
      onChange={vi.fn()}
      report={null}
      reportLoading={false}
      reportError={null}
      showReport
      {...overrides}
    />,
  );
}

describe("GeoBindingEditor", () => {
  it("offers only number properties for latitude and longitude", () => {
    const markup = render({
      value: { kind: "lat_lon", lat_property: "latitude", lon_property: "longitude" },
    });
    expect(markup).toContain('value="latitude"');
    expect(markup).toContain('value="longitude"');
    // A string property is never a coordinate; the server refuses it, so the
    // editor must not offer it.
    expect(markup).not.toContain('value="address"');
  });

  it("offers only geometry properties for a wkt binding", () => {
    const markup = render({ value: { kind: "wkt", geometry_property: "footprint" } });
    expect(markup).toContain('value="footprint"');
    expect(markup).not.toContain('value="latitude"');
  });

  it("offers the draw-shape switch for a geometry binding only, on by default", () => {
    const geometry = render({ value: { kind: "geojson", geometry_property: "footprint" } });
    expect(geometry).toContain('data-testid="geo-binding-draw-shape"');
    expect(geometry).toMatch(/data-testid="geo-binding-draw-shape"[^>]*checked=""/);
    const off = render({
      value: { kind: "geojson", geometry_property: "footprint", draw_shape: false },
    });
    expect(off).not.toMatch(/data-testid="geo-binding-draw-shape"[^>]*checked=""/);
    const points = render({ value: { kind: "lat_lon", lat_property: "lat", lon_property: "lon" } });
    expect(points).not.toContain("geo-binding-draw-shape");
  });

  it("says so when the type declares nothing bindable", () => {
    const markup = render({
      properties: [{ name: "address", type: "string" }],
      value: { kind: "wkt" },
    });
    expect(markup).toContain("No shape details yet");
  });

  it("offers to create missing geographic properties inside the editor", () => {
    const coordinateMarkup = render({
      properties: [],
      value: { kind: "lat_lon" },
      onCreateProperties: vi.fn(),
    });
    const geometryMarkup = render({
      properties: [],
      value: { kind: "geojson" },
      onCreateProperties: vi.fn(),
    });

    expect(coordinateMarkup).toContain("Create latitude and longitude details");
    expect(geometryMarkup).toContain("Create shape detail");
  });

  it("keeps a binding that names a removed property visible instead of rewriting it", () => {
    const markup = render({
      properties: [{ name: "latitude", type: "number" }],
      value: { kind: "lat_lon", lat_property: "latitude", lon_property: "lon_deg" },
    });
    expect(markup).toContain('value="lon_deg"');
    expect(markup).toContain("not a declared detail");
  });

  it("shows the resolve rate so a wrong binding is visible", () => {
    const report: GeoPlacementTypeReport = {
      bound: true,
      binding_kind: "lat_lon",
      entities: 4_812,
      placed: 3,
      out_of_range: 0,
      unparsed: 4_809,
      missing: 0,
      reasons: { non_numeric: 4_809 },
    };
    const markup = render({
      value: { kind: "lat_lon", lat_property: "latitude", lon_property: "longitude" },
      report,
    });
    expect(markup).toContain("Items placed: 3 of 4,812");
    expect(markup).toContain("value is not a number");
    expect(markup).toContain("4,809");
  });

  it("counts entities still waiting on a deferred placement pass", () => {
    // A binding saved above the inline cap places in resumable slices, so
    // until the pass finishes every status count is zero while the entities
    // exist. Summing the statuses would render "Items placed: 0 of 0",
    // which reads as a type with nothing to place rather than a job someone
    // has to go finish -- and an operator would have no way to tell.
    const report: GeoPlacementTypeReport = {
      bound: true,
      binding_kind: "lat_lon",
      entities: 42_000,
      placed: 0,
      out_of_range: 0,
      unparsed: 0,
      missing: 0,
      reasons: {},
    };
    const markup = render({
      value: { kind: "lat_lon", lat_property: "latitude", lon_property: "longitude" },
      report,
    });
    expect(markup).toContain("Items placed: 0 of 42,000");
    expect(markup).not.toContain("Items placed: 0 of 0");
  });

  it("renders no report section for an unbound type", () => {
    expect(render({ value: {} })).not.toContain("Items placed:");
  });
});
