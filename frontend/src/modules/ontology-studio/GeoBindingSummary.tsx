import { useI18n } from "@/lib/i18n";
import type { GeoBinding } from "./schemaApi";

// One plain line: which properties hold the position, and whether positions
// are dated or one current value.
export function GeoBindingSummary({ value }: { value: GeoBinding }) {
  const { t: i18nT } = useI18n();
  let text: string | null = null;
  if (value.kind === "lat_lon" && value.lat_property && value.lon_property) {
    const where = { lat: value.lat_property, lon: value.lon_property };
    text = value.temporal
      ? i18nT(
          "Position comes from {lat} and {lon}. Positions are dated, so the map keeps their history.",
          where,
        )
      : i18nT(
          "Position comes from {lat} and {lon}. One current position, replaced by each write.",
          where,
        );
  } else if (
    (value.kind === "wkt" || value.kind === "geojson") &&
    value.geometry_property
  ) {
    text = i18nT("Shape comes from {geometry}. One current shape.", {
      geometry: value.geometry_property,
    });
  }
  if (!text) return null;
  return (
    <p
      className="text-[11px] text-muted-foreground"
      data-testid="geo-binding-summary"
    >
      {text}
    </p>
  );
}
