import type { GeoBinding, OntologyProperty } from "./schemaApi";

export type PropertyKind = "static" | "time-varying" | "geometry" | "json";

/** How a property's values behave over time. Mirrors the backend: a geometry
 *  or json property is never temporal. */
export function propertyKind(property: OntologyProperty): PropertyKind {
  if (property.type === "geometry") return "geometry";
  if (property.type === "json") return "json";
  return property.temporal === true ? "time-varying" : "static";
}

/** The coordinates a temporal lat_lon binding keeps as dated positions. */
export function geoDatedProperties(binding: GeoBinding): ReadonlySet<string> {
  if (binding.kind !== "lat_lon" || binding.temporal !== true) return new Set();
  return new Set(
    [binding.lat_property, binding.lon_property].filter(
      (name): name is string => Boolean(name),
    ),
  );
}
