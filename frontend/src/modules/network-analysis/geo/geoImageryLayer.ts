import { BitmapLayer } from "@deck.gl/layers";

import type { EntityMediaKind, OperationalMediaMetadata } from "../entityMedia";
import { GEO_OVERLAY_PARAMETERS } from "./geoDepth";
import type { GeoTemporalSelection } from "./geoTemporal";

export interface GeoImageryFrame {
  id: string;
  name: string;
  url: string;
  metadata: OperationalMediaMetadata;
  mediaKind?: EntityMediaKind;
}

export function selectGeoImageryFrame(
  frames: readonly GeoImageryFrame[],
  temporal: GeoTemporalSelection,
): GeoImageryFrame | null {
  const playheadMilliseconds = temporal.playheadEpochSeconds * 1_000;
  return (
    frames
      .map((frame) => ({
        frame,
        time: Date.parse(frame.metadata.captured_at ?? ""),
      }))
      .filter(
        ({ frame, time }) =>
          frame.mediaKind !== "video" &&
          frame.mediaKind !== "unsupported" &&
          frameBounds(frame) &&
          Number.isFinite(time),
      )
      .filter(({ time }) => time <= playheadMilliseconds)
      .sort((left, right) => right.time - left.time)[0]?.frame ?? null
  );
}

export function createGeoImageryLayer(
  frame: GeoImageryFrame | null,
  modelMatrix: number[],
) {
  if (!frame) return null;
  const bounds = frameBounds(frame);
  if (!bounds) return null;
  return new BitmapLayer({
    id: `geo-operational-imagery-${frame.id}`,
    image: frame.url,
    bounds,
    opacity: 0.64,
    modelMatrix: modelMatrix as never,
    parameters: GEO_OVERLAY_PARAMETERS,
    pickable: false,
  });
}

function frameBounds(
  frame: GeoImageryFrame,
): [number, number, number, number] | null {
  const { footprint, longitude, latitude } = frame.metadata;
  if (Array.isArray(footprint) && footprint.length >= 3) {
    const valid = footprint.filter(
      (point) =>
        Array.isArray(point) &&
        point.length >= 2 &&
        Number.isFinite(point[0]) &&
        Number.isFinite(point[1]),
    );
    if (valid.length >= 3) {
      const longitudes = valid.map((point) => point[0]);
      const latitudes = valid.map((point) => point[1]);
      return [
        Math.min(...longitudes),
        Math.min(...latitudes),
        Math.max(...longitudes),
        Math.max(...latitudes),
      ];
    }
  }
  if (!Number.isFinite(longitude) || !Number.isFinite(latitude)) return null;
  return [
    longitude! - 0.001,
    latitude! - 0.001,
    longitude! + 0.001,
    latitude! + 0.001,
  ];
}
