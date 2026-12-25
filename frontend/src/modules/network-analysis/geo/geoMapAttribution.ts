/**
 * The credit the map is required to display, and how it gets on screen without
 * a caller having to remember it.
 *
 * OpenStreetMap's licence requires attribution wherever its data is shown, and
 * OpenFreeMap asks for the same for serving it. Neither is chrome and neither is
 * a preference: a deployment that draws this ground without these strings is
 * using the data outside its licence.
 *
 * So attribution is not a component the pane renders next to the map. It is an
 * argument to the map's own constructor (see ``useGeoMapLibre``), which means
 * there is no code path that produces a drawn map without it -- the way to
 * remove the credit would be to remove the map.
 *
 * WHAT IS PASSED IS ONLY WHAT THE STYLE DOES NOT ALREADY SAY. MapLibre's
 * attribution control already collects the ``attribution`` string every source
 * in the style declares, and the published styles declare OpenStreetMap. Adding
 * ours unconditionally would print the same credit twice, which reads as a bug
 * and makes people want to delete one of them. So the required set is compared
 * against what the style declares, and only the gap is added.
 */

import type { MutableRefObject } from "react";
import { AttributionControl } from "maplibre-gl";
import type { Map as MapLibreMap } from "maplibre-gl";

import type { GeoStyleDocument } from "./geoMapStyle";

/** Linked, because the OSM licence asks for a link to the copyright page where
 *  the medium allows one. ``rel="noreferrer"`` for the reason every outbound
 *  link in this app carries it: the target must not learn which pane it was
 *  opened from. */
export const OSM_ATTRIBUTION =
  '<a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noreferrer">&copy; OpenStreetMap contributors</a>';

export const OPENFREEMAP_ATTRIBUTION =
  '<a href="https://openfreemap.org" target="_blank" rel="noreferrer">OpenFreeMap</a>';

/** Both credits, in the order they are shown. */
export const GEO_REQUIRED_ATTRIBUTION: readonly string[] = [
  OSM_ATTRIBUTION,
  OPENFREEMAP_ATTRIBUTION,
];

/** Markup reduced to the words a reader actually sees, lowercased.
 *
 *  Comparison has to happen on the TEXT: a style declaring
 *  ``<a href="...">OpenStreetMap contributors</a>`` and our own string differ in
 *  every character of their markup and say the identical thing, and matching on
 *  the raw strings would print the credit twice on every published style. */
export function attributionText(markup: string): string {
  return markup
    .replace(/<[^>]*>/g, "")
    .replace(/&copy;/gi, "")
    .replace(/[^a-z0-9]+/gi, " ")
    .trim()
    .toLowerCase();
}

/** Every attribution the style's own sources declare. */
export function styleAttributions(style: GeoStyleDocument): string[] {
  const declared: string[] = [];
  for (const source of Object.values(style.sources ?? {})) {
    const attribution = source?.attribution;
    if (typeof attribution === "string" && attribution.trim()) {
      declared.push(attribution.trim());
    }
  }
  return declared;
}

/**
 * The required credits the style does NOT already carry.
 *
 * A style that declares neither yields both, which is the case that matters: a
 * style document whose sources carry no attribution at all would otherwise draw
 * OpenStreetMap data with no credit anywhere on screen.
 */
export function missingRequiredAttribution(style: GeoStyleDocument): string[] {
  // A style with no sources draws nobody's data. That is the pane with no
  // basemap configured, where the whole map is a graticule this repo generates,
  // and crediting OpenStreetMap for it would be a false claim about where the
  // picture came from rather than a licence being honoured.
  if (Object.keys(style.sources ?? {}).length === 0) return [];
  const declared = styleAttributions(style).map(attributionText);
  return GEO_REQUIRED_ATTRIBUTION.filter((required) => {
    const text = attributionText(required);
    // Substring rather than equality: a source commonly declares one string
    // carrying several credits at once ("(c) OpenFreeMap (c) OpenStreetMap
    // contributors"), and an equality test would read that as neither.
    return !declared.some((existing) => existing.includes(text));
  });
}

/** Replace the mounted control when a new style changes its declared credits. */
export function applyGeoAttribution(
  map: MapLibreMap,
  style: GeoStyleDocument,
  ref: MutableRefObject<AttributionControl | null>,
): void {
  if (ref.current) map.removeControl(ref.current);
  const control = new AttributionControl({
    compact: true,
    customAttribution: missingRequiredAttribution(style),
  });
  ref.current = control;
  map.addControl(control);
}
