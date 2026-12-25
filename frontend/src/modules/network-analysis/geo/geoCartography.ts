import { cartography, type Theme } from "@lodge-labs/maps/cartography";
import type { GeoStyleDocument } from "./geoMapStyle";

export const MAP_THEMES = ["lodge:canvas", "lodge:carbon", "lodge:atlas"] as const;

export function mapTheme(value: unknown): Theme | null {
  const match = MAP_THEMES.find((name) => name === value);
  return match ? (match.slice(6) as Theme) : null;
}

// Only substitute drawing instructions. Sources, credits, fonts and request
// policy remain those of the audited deployment document.
export function themedDocument(
  document: GeoStyleDocument,
  choice: string | null,
): GeoStyleDocument {
  const theme = mapTheme(choice);
  if (!theme) return document;
  const source = document.layers.find(
    (l) => l["source-layer"] === "transportation" && l.source &&
      document.sources[l.source]?.type === "vector",
  )?.source;
  if (!source) return document;
  const layers = cartography(theme,source,{labels:Boolean(document.glyphs)});
  return {...document, layers: layers.map(layer => ({...layer}))};
}
