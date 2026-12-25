import { describe, expect, it } from "vitest";
import {
  PROPERTY_TYPES,
  geoBindingPayload,
  normalizeGeoBinding,
  validateGeoBinding,
  type OntologyProperty,
} from "./schemaApi";

function property(name: string, type: string): OntologyProperty {
  return { name, type };
}

const PROPERTIES: OntologyProperty[] = [
  property("latitude", "number"),
  property("longitude", "number"),
  property("footprint", "geometry"),
  property("address", "string"),
];

describe("PROPERTY_TYPES", () => {
  it("offers the geometry type a wkt / geojson binding requires", () => {
    expect(PROPERTY_TYPES).toContain("geometry");
  });
});

describe("normalizeGeoBinding", () => {
  it("treats anything unreadable as unbound", () => {
    expect(normalizeGeoBinding(null)).toEqual({});
    expect(normalizeGeoBinding({})).toEqual({});
    expect(normalizeGeoBinding({ kind: "utm" })).toEqual({});
  });

  it("keeps only the keys the kind uses", () => {
    expect(
      normalizeGeoBinding({
        kind: "wkt",
        geometry_property: "footprint",
        lat_property: "latitude",
      }),
    ).toEqual({ kind: "wkt", geometry_property: "footprint" });
  });
});

describe("geoBindingPayload draw_shape", () => {
  it("sends draw_shape only when it was turned off", () => {
    expect(geoBindingPayload({ kind: "geojson", geometry_property: "footprint" })).toEqual({
      kind: "geojson",
      geometry_property: "footprint",
    });
    expect(
      geoBindingPayload({ kind: "geojson", geometry_property: "footprint", draw_shape: false }),
    ).toEqual({ kind: "geojson", geometry_property: "footprint", draw_shape: false });
  });
});

describe("normalizeGeoBinding draw_shape", () => {
  it("keeps an explicit draw_shape and drops a non-boolean one", () => {
    expect(
      normalizeGeoBinding({ kind: "geojson", geometry_property: "footprint", draw_shape: false }),
    ).toEqual({ kind: "geojson", geometry_property: "footprint", draw_shape: false });
    expect(
      normalizeGeoBinding({ kind: "wkt", geometry_property: "footprint", draw_shape: "no" }),
    ).toEqual({ kind: "wkt", geometry_property: "footprint" });
  });
});

describe("validateGeoBinding", () => {
  it("accepts an unbound type", () => {
    expect(validateGeoBinding({}, PROPERTIES)).toBeNull();
  });

  it("accepts a well-formed lat/lon binding", () => {
    expect(
      validateGeoBinding(
        { kind: "lat_lon", lat_property: "latitude", lon_property: "longitude" },
        PROPERTIES,
      ),
    ).toBeNull();
  });

  it("refuses a binding naming a property the type does not declare", () => {
    expect(
      validateGeoBinding(
        { kind: "lat_lon", lat_property: "lat", lon_property: "longitude" },
        PROPERTIES,
      ),
    ).toMatch(/not a declared detail/);
  });

  it("refuses a lat/lon binding onto a string property", () => {
    expect(
      validateGeoBinding(
        { kind: "lat_lon", lat_property: "address", lon_property: "longitude" },
        PROPERTIES,
      ),
    ).toMatch(/declared string/);
  });

  it("refuses the same property for latitude and longitude", () => {
    expect(
      validateGeoBinding(
        { kind: "lat_lon", lat_property: "latitude", lon_property: "latitude" },
        PROPERTIES,
      ),
    ).toMatch(/different details/);
  });

  it("refuses a wkt binding onto a string property", () => {
    expect(
      validateGeoBinding({ kind: "wkt", geometry_property: "address" }, PROPERTIES),
    ).toMatch(/needs a geometry detail/);
  });

  it("accepts a geojson binding onto a geometry property", () => {
    expect(
      validateGeoBinding(
        { kind: "geojson", geometry_property: "footprint" },
        PROPERTIES,
      ),
    ).toBeNull();
  });

  it("asks for a choice rather than silently unbinding", () => {
    expect(validateGeoBinding({ kind: "wkt" }, PROPERTIES)).toMatch(/Choose the/);
  });
});

describe("geoBindingPayload", () => {
  it("returns null for an unbound type so the PATCH clears the field", () => {
    expect(geoBindingPayload({})).toBeNull();
  });

  it("emits only the keys the backend allows for the kind", () => {
    expect(
      geoBindingPayload({
        kind: "lat_lon",
        lat_property: "latitude",
        lon_property: "longitude",
        geometry_property: "footprint",
      }),
    ).toEqual({
      kind: "lat_lon",
      lat_property: "latitude",
      lon_property: "longitude",
    });
  });
});

describe("keys the editor does not edit", () => {
  it("survive a load and save unchanged, so a Studio edit never restyles the map", () => {
    const stored = {
      kind: "wkt",
      geometry_property: "footprint",
      draw_order: 4,
      render_as: "cluster",
      height_property: "height_ft",
      base_height_property: "base_ft",
      height_unit: "ft",
      color_property: "status",
      color_scale: "categorical",
    };
    expect(geoBindingPayload(normalizeGeoBinding(stored))).toEqual(stored);
    const point = {
      kind: "lat_lon",
      lat_property: "latitude",
      lon_property: "longitude",
      render_as: "cluster",
    };
    expect(geoBindingPayload(normalizeGeoBinding(point))).toEqual(point);
  });

  it("carries a key added later without the editor knowing it", () => {
    const stored = { kind: "geojson", geometry_property: "footprint", srid: 4326, future_key: true };
    expect(geoBindingPayload(normalizeGeoBinding(stored))).toEqual(stored);
  });

  it("never sends an editor-owned key from the carried set", () => {
    const binding = normalizeGeoBinding({
      kind: "wkt",
      geometry_property: "footprint",
      draw_order: 2,
    });
    expect(binding.carried).toEqual({ draw_order: 2 });
    expect(
      geoBindingPayload({ ...binding, geometry_property: "outline" }),
    ).toEqual({ kind: "wkt", geometry_property: "outline", draw_order: 2 });
  });
});
