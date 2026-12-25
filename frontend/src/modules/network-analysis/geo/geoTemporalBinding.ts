import type { EntityTypeDetail } from "@/modules/ontology-studio/schemaApi";

function stringField(value: unknown): string | null {
  return typeof value === "string" && value.trim() ? value.trim() : null;
}

/** Convert a mistaken static lat/lon mapping into valid-time field playback. */
export function temporalBindingFromStatic(
  type: Pick<EntityTypeDetail, "geo_binding" | "geo_track_binding">,
): Record<string, string> | null {
  if (type.geo_track_binding?.kind === "lat_lon_series") return null;
  if (type.geo_binding?.kind !== "lat_lon") return null;
  const lat = stringField(type.geo_binding.lat_property);
  const lon = stringField(type.geo_binding.lon_property);
  if (!lat || !lon || lat === lon) return null;
  return { kind: "lat_lon_series", lat_property: lat, lon_property: lon };
}
