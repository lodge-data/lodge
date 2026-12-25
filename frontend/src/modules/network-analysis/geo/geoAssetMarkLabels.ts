/**
 * The text beside a location-history mark: who it is and, for a telemetry fix,
 * how old the fix is. Styled exactly like the facility labels, halo included,
 * so the one thing the mark asserts stays readable over any basemap.
 */

import { defineSourceText } from "@/lib/i18n";

import { declutterLabels, labelBoxSize } from "@lodge-labs/gpu-graph";
import type { GeoTheme } from "./geoBasemap";
import type { GeoAssetMarker } from "./geoAssetMarks";
import { lngLatToMercator, mercatorWorldSize } from "./geoCoordinates";
import { formatGeoHistoryInterval } from "./geoHistory";
import { geoIconRadiusPx } from "./geoMarkMode";

/**
 * Halo behind the age text, per theme.
 *
 * The same values the facility labels use, because the problem is identical: a
 * name -- or a time -- crosses water, land and a dense interchange within its
 * own length, and ink alone is legible over exactly one of them.
 */
export const GEO_ASSET_LABEL_HALO: Record<
  GeoTheme,
  [number, number, number, number]
> = {
  dark: [6, 9, 16, 255],
  light: [255, 255, 255, 255],
};
export const GEO_ASSET_LABEL_INK: [number, number, number, number] = [
  255, 255, 255, 255,
];
export const GEO_ASSET_LABEL_BACKGROUND: [number, number, number, number] = [
  15, 23, 42, 242,
];

/** Distance-field settings the outline needs. The halo cannot be wider than
 *  the field that carries it: ``radius`` is how far from the glyph edge the
 *  field is still sampled and ``buffer`` is the atlas padding that stops a fat
 *  halo being clipped by the neighbouring glyph. Copied from the facility
 *  labels, where these were tuned against a real basemap. */
export const GEO_ASSET_LABEL_FONT_SETTINGS = {
  sdf: true,
  fontSize: 64,
  buffer: 12,
  radius: 20,
  cutoff: 0.25,
} as const;

/** Outline width in pixels. Six, tuned on the facility labels against a
 *  basemap of any kind; three disappeared over anything but a dark canvas. */
export const ASSET_LABEL_OUTLINE_WIDTH = 6;

/**
 * The age of a fix, in the coarsest unit that is still true.
 *
 * Coarse on purpose. "1023s ago" is precision the feed does not have and an
 * operator cannot use; what they act on is whether an asset reported in the
 * last few minutes, this morning, or last week. Seconds are never shown for
 * the same reason a facility's coordinate is not shown to seven decimals.
 */
export function assetAgeLabel(ageSeconds: number): string {
  if (!Number.isFinite(ageSeconds)) return defineSourceText("unknown");
  const future = ageSeconds < 0;
  const absoluteSeconds = Math.abs(ageSeconds);
  if (absoluteSeconds < 60) {
    return future
      ? defineSourceText("less than 1m from now")
      : defineSourceText("just now");
  }
  const suffix = future ? "from now" : "ago";
  const minutes = Math.floor(absoluteSeconds / 60);
  if (minutes < 60)
    return defineSourceText("{value0}m {value1}", {
      value0: minutes,
      value1: suffix,
    });
  const hours = Math.floor(minutes / 60);
  if (hours < 24)
    return defineSourceText("{value0}h {value1}", {
      value0: hours,
      value1: suffix,
    });
  return defineSourceText("{value0}d {value1}", {
    value0: Math.floor(hours / 24),
    value1: suffix,
  });
}

export const ASSET_LABEL_FONT_SIZE = 12;
const ASSET_LABEL_MIN_ZOOM = 11;

export function assetMarkerLabel(
  marker: GeoAssetMarker,
  nowEpochSeconds: number,
): string {
  const latest = marker.intervals?.[marker.intervals.length - 1];
  // A dated place says where someone is, not how fresh a feed is: "2,431d
  // ago" under a person's home is a telemetry reading it does not have.
  const age = latest
    ? formatGeoHistoryInterval(latest)
    : marker.dated
      ? null
      : assetAgeLabel(nowEpochSeconds - marker.atEpochSeconds);
  const name =
    marker.count === 1
      ? marker.entityName
      : defineSourceText("{value0} {value1}s", {
          value0: marker.count,
          value1: marker.entityType.replaceAll("_", " "),
        });
  return age === null ? name : `${name} · ${age}`;
}

/** Keep only identity labels with enough screen room to be read. */
export function declutterGeoAssetLabels(
  markers: readonly GeoAssetMarker[],
  zoom: number,
  nowEpochSeconds: number = Date.now() / 1_000,
): GeoAssetMarker[] {
  if (zoom < ASSET_LABEL_MIN_ZOOM) return [];
  const scale = mercatorWorldSize(zoom);
  const labelGap = geoIconRadiusPx(zoom) + 7;
  return declutterLabels(markers, {
    anchor: (marker) => {
      const [x, y] = lngLatToMercator(
        marker.position[0],
        marker.position[1],
        scale,
      );
      return {
        x,
        y,
        offsetY: -labelGap,
        ...labelBoxSize(
          assetMarkerLabel(marker, nowEpochSeconds),
          ASSET_LABEL_FONT_SIZE,
        ),
      };
    },
  });
}
