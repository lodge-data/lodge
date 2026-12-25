/**
 * Moving assets have no placement row: their position and timestamp come from
 * the selected track instant. Their declared icon distinguishes them from
 * fixed facilities, while the relative-time label states when that position
 * applies. Marks share the trail's position, height included, so they stay
 * on the road on tilted terrain.
 */

import { IconLayer, ScatterplotLayer, TextLayer } from "@deck.gl/layers";
import { COORDINATE_SYSTEM } from "@deck.gl/core";

import { GEO_OVERLAY_PARAMETERS } from "./geoDepth";
import { geoTrackPosition } from "./geoTracks";
import type { GeoTrackScene } from "./geoTracks";
import type { GeoTrackPosition } from "./geoTracks";
import type { GeoTheme } from "./geoBasemap";
import { LABEL_FONT_FAMILY } from "@lodge-labs/gpu-graph";

import type { GeoHistoryInterval } from "./geoHistory";
import type { GeoIconAtlas } from "./geoIconAtlas";
import {
  lngLatToMercator,
  mercatorWorldSize,
  nearbyPositionKey,
} from "./geoCoordinates";
import { geoIconRadiusPx } from "./geoMarkMode";
import type { GeoAssetMarkFill } from "./geoAssetMarkKey";
import {
  ASSET_LABEL_FONT_SIZE,
  ASSET_LABEL_OUTLINE_WIDTH,
  GEO_ASSET_LABEL_BACKGROUND,
  GEO_ASSET_LABEL_FONT_SETTINGS,
  GEO_ASSET_LABEL_HALO,
  GEO_ASSET_LABEL_INK,
  assetMarkerLabel,
  declutterGeoAssetLabels,
} from "./geoAssetMarkLabels";

export const GEO_ASSET_MARK_LAYER_ID = "network-geo-asset-marks";
const EMPTY_IDS: ReadonlySet<string> = new Set();
export const GEO_ASSET_MARK_BACKGROUND_LAYER_ID =
  "network-geo-asset-mark-backgrounds";
export const GEO_ASSET_LABEL_LAYER_ID = "network-geo-asset-ages";

/**
 * Beyond this, an asset's last fix is STALE and the mark says so in the muted
 * colour as well as in its text.
 *
 * Fifteen minutes, which is the trail window's own length
 * (``GEO_TRACK_TRAIL_SECONDS``). That is not a coincidence and it is the reason
 * to pick it: past that point the asset has no bright trail left either, so the
 * mark and the trail agree about whether this asset is currently moving.
 */
export const GEO_ASSET_STALE_SECONDS = 900;

export interface GeoAssetMark {
  entityId: string;
  entityName: string;
  entityType: string;
  sourceKey: string;
  position: GeoTrackPosition;
  /** Epoch seconds of the observation this mark stands on. */
  atEpochSeconds: number;
  /** How old that observation is, at the moment the scene was drawn. */
  ageSeconds: number;
  stale: boolean;
  /** A dated place (a valid-time location such as a home or an office), not
   *  a telemetry fix. At the entity's current place it is drawn as the
   *  entity itself; see ``geoAssetMarkKey``. */
  dated?: boolean;
  /** Set only by the all-time history view: when the entity was at this
   *  place, oldest first. A replay mark stands at one instant and has none. */
  intervals?: GeoHistoryInterval[];
}

export interface GeoAssetMarker extends GeoAssetMark {
  /** All assets represented by this screen-space marker. */
  entityIds: string[];
  count: number;
}

export interface BuildGeoAssetMarksOptions {
  scene: GeoTrackScene;
  /** The instant the pane is drawing. The trail layers use the window end
   *  rather than wall-clock now, and this must use the SAME instant or the
   *  mark stands somewhere the trail does not reach. */
  atEpochSeconds: number;
}

/**
 * One mark per trail, at the position that trail has reached.
 *
 * A trail whose window does not contain the instant yields nothing rather than
 * a mark at its nearest end: ``geoTrackPosition`` already refuses to
 * extrapolate, because a truck drawn at the last place it was seen four hours
 * ago -- with no indication that is what it is -- is the exact false confidence
 * this module exists to avoid. Here the refusal is honoured rather than worked
 * around; the asset simply has no mark for that instant.
 */
export function buildGeoAssetMarks({
  scene,
  atEpochSeconds,
}: BuildGeoAssetMarksOptions): GeoAssetMark[] {
  const marks: GeoAssetMark[] = [];
  for (const trail of scene.trails) {
    if (trail.provenance !== "planned") continue;
    const stamps = trail.epochSeconds;
    const lastStamp = stamps[stamps.length - 1];
    // Past the end, the asset's LAST KNOWN position is its position, and the
    // age says how old that is. `geoTrackPosition` returns null outside the
    // span, which is right for interpolation and wrong for a mark: with no
    // fallback, a fleet whose runs ended at staggered times shows ONE ring --
    // whichever asset happened to still be moving at the drawn instant -- and
    // the other seven vanish rather than reading "last seen here, 3h ago".
    //
    // FORWARD ONLY, and the asymmetry is the point. Before an asset's first
    // fix there is no last known position, and drawing one would place it
    // somewhere it had not been observed yet. That stays null.
    const position =
      geoTrackPosition(trail, atEpochSeconds) ??
      (atEpochSeconds > lastStamp && trail.path.length > 0
        ? trail.path[trail.path.length - 1]
        : null);
    if (!position) continue;
    // The fix the mark stands ON, which is the last one at or before the
    // instant -- not the last one in the trail. At a playhead mid-window those
    // differ, and reporting the trail's newest fix would date the mark from an
    // observation that has not happened yet at the moment being drawn.
    let observedAt = stamps[0];
    for (const stamp of stamps) {
      if (stamp > atEpochSeconds) break;
      observedAt = stamp;
    }
    const ageSeconds = atEpochSeconds - observedAt;
    marks.push({
      entityId: trail.entityId,
      entityName: trail.entityName,
      entityType: trail.entityType,
      sourceKey: trail.sourceKey,
      position,
      atEpochSeconds: observedAt,
      ageSeconds,
      stale: ageSeconds >= GEO_ASSET_STALE_SECONDS,
    });
  }
  // Raw observations are point evidence. Keep the last fix at or before the
  // playhead as a last-known-position mark, but never interpolate between
  // fixes: that would turn two samples into an invented travel path.
  const fixesBySource = new Map<string, (typeof scene.fixes)[number]>();
  for (const fix of scene.fixes) {
    if (fix.epochSeconds > atEpochSeconds) continue;
    const key = `${fix.entityId}:${fix.sourceKey}`;
    const existing = fixesBySource.get(key);
    if (!existing || existing.epochSeconds < fix.epochSeconds) {
      fixesBySource.set(key, fix);
    }
  }
  for (const fix of fixesBySource.values()) {
    const ageSeconds = atEpochSeconds - fix.epochSeconds;
    marks.push({
      entityId: fix.entityId,
      entityName: fix.entityName,
      entityType: fix.entityType,
      sourceKey: fix.sourceKey,
      position: fix.position,
      atEpochSeconds: fix.epochSeconds,
      ageSeconds,
      stale: ageSeconds >= GEO_ASSET_STALE_SECONDS,
    });
  }
  // Valid-time coordinates are states, not telemetry. They appear only while
  // their declared interval contains the playhead and never become a stale
  // last-known fix after valid_to.
  for (const state of scene.states ?? []) {
    if (state.epochSeconds > atEpochSeconds) continue;
    if (
      state.validUntilEpochSeconds !== null &&
      atEpochSeconds > state.validUntilEpochSeconds
    ) {
      continue;
    }
    const ageSeconds = atEpochSeconds - state.epochSeconds;
    marks.push({
      entityId: state.entityId,
      entityName: state.entityName,
      entityType: state.entityType,
      sourceKey: state.sourceKey,
      position: state.position,
      atEpochSeconds: state.epochSeconds,
      ageSeconds,
      stale: false,
      dated: true,
    });
  }
  // A resource can have both telemetry and an approved plan. They describe one
  // asset, not two markers. An ACTIVE approved trajectory owns the animated
  // mark: its road vertices and schedule provide a continuous position, while
  // raw observations remain discrete evidence in the fixes layer. Letting each
  // fresh fix replace that position makes a valid route visibly stop and jump
  // at the feed cadence. Outside the plan's span no planned mark is produced,
  // so telemetry remains the last-known-position source for ordinary live
  // assets and for completed or not-yet-started runs.
  const byEntity = new Map<string, GeoAssetMark>();
  for (const mark of marks) {
    const existing = byEntity.get(mark.entityId);
    const existingPlanned = existing?.sourceKey.startsWith("planned:") ?? false;
    const markPlanned = mark.sourceKey.startsWith("planned:");
    if (
      !existing ||
      (!existingPlanned && markPlanned) ||
      (!existingPlanned &&
        !markPlanned &&
        mark.atEpochSeconds > existing.atEpochSeconds)
    ) {
      byEntity.set(mark.entityId, mark);
    }
  }
  return [...byEntity.values()];
}

const ASSET_MARKER_OUTLINE: Record<GeoTheme, [number, number, number, number]> =
  {
    dark: [6, 9, 16, 255],
    light: [30, 41, 59, 255],
  };
const ASSET_MARKER_ICON: [number, number, number, number] = [
  255, 255, 255, 255,
];

/**
 * Collapse markers whose plates would overlap at the current zoom.
 *
 * This is screen-space grouping, not geographic aggregation: zooming in
 * separates the assets again. The freshest observation represents a group,
 * so the visible age never implies that every member is older than it is.
 */
export function groupGeoAssetMarks(
  marks: readonly GeoAssetMark[],
  zoom: number,
): GeoAssetMarker[] {
  const scale = mercatorWorldSize(zoom);
  const groupDistance = geoIconRadiusPx(zoom) * 2 + 4;
  const groups: Array<{ marker: GeoAssetMarker; x: number; y: number }> = [];
  for (const mark of [...marks].sort((a, b) => a.ageSeconds - b.ageSeconds)) {
    const [x, y] = lngLatToMercator(mark.position[0], mark.position[1], scale);
    const existing = groups.find(
      (group) => Math.hypot(group.x - x, group.y - y) < groupDistance,
    );
    if (existing) {
      existing.marker.entityIds.push(mark.entityId);
      existing.marker.count += 1;
      continue;
    }
    groups.push({
      marker: { ...mark, entityIds: [mark.entityId], count: 1 },
      x,
      y,
    });
  }
  return groups.map(({ marker }) => marker);
}

/** Whether a mark stands within a block of its entity's placed dot.
 *  ``placedPositionKeys`` are ``nearbyPositionKey`` values. */
function isAtPlacement(
  mark: GeoAssetMark,
  placedPositionKeys: ReadonlyMap<string, string>,
): boolean {
  return (
    placedPositionKeys.get(mark.entityId) ===
    nearbyPositionKey(mark.position[0], mark.position[1])
  );
}

/** A placed dot owns everything at its coordinate -- labels, fan-out, the
 *  card -- so a mark within a block of it is the same person drawn twice.
 *  Only a mark somewhere else (a replay instant away from the placed spot, a
 *  past place in all time) adds anything. */
export function marksAwayFromPlacement(
  marks: readonly GeoAssetMark[],
  placedPositionKeys: ReadonlyMap<string, string>,
): GeoAssetMark[] {
  return marks.filter((mark) => !isAtPlacement(mark, placedPositionKeys));
}

/** Entities with a mark ON their placed spot. ``marksAwayFromPlacement``
 *  leaves that place to the placed dot, so the dot must stay drawn: hiding it
 *  because the entity has other (earlier) places erased its current one. */
export function entitiesMarkedAtPlacement(
  marks: readonly GeoAssetMark[],
  placedPositionKeys: ReadonlyMap<string, string>,
): Set<string> {
  return new Set(
    marks
      .filter((mark) => isAtPlacement(mark, placedPositionKeys))
      .map((mark) => mark.entityId),
  );
}

/** Entities whose earliest dated place in the read window is still ahead of
 *  the instant. Their stored placement is a later fact and must not stand in
 *  for a whereabouts the data does not have yet, so the scene hides them. An
 *  entity with no dated place in the window is not here: nothing is known to
 *  contradict its placement. A second of tolerance absorbs a source clock a
 *  hair ahead of the browser's at the live edge. */
export function geoEntitiesAbsentAt(
  scene: Pick<GeoTrackScene, "trails" | "fixes" | "states">,
  atEpochSeconds: number,
): Set<string> {
  const earliest = new Map<string, number>();
  const note = (entityId: string, stamp: number | undefined) => {
    if (stamp === undefined || !Number.isFinite(stamp)) return;
    const known = earliest.get(entityId);
    if (known === undefined || stamp < known) earliest.set(entityId, stamp);
  };
  for (const trail of scene.trails) note(trail.entityId, trail.epochSeconds[0]);
  for (const fix of scene.fixes) note(fix.entityId, fix.epochSeconds);
  for (const state of scene.states ?? []) note(state.entityId, state.epochSeconds);
  const absent = new Set<string>();
  for (const [entityId, stamp] of earliest) {
    if (stamp > atEpochSeconds + 1) absent.add(entityId);
  }
  return absent;
}

export interface GeoAssetMarkLayerOptions {
  marks: GeoAssetMark[];
  /** Members of an open spiderfy fan: their proxies stand in for them. */
  hiddenEntityIds?: ReadonlySet<string>;
  theme: GeoTheme;
  /** The colour each mark wears; the fan and the key use the same one. */
  fill: GeoAssetMarkFill;
  /** Distinguishes a second set of these layers in one scene. */
  layerIdSuffix?: string;
  /** Selecting an asset opens the same detail panel a facility does. Without
   *  it the marks are decoration: an operator can see a truck and not ask the
   *  pane anything about it. */
  onSelectEntity?: (entityId: string, marker: GeoAssetMarker) => void;
  /** The pane's ground matrix; see ``geoElevation``. */
  modelMatrix?: readonly number[];
  iconByType: ReadonlyMap<string, string>;
  iconAtlas: GeoIconAtlas | null;
  zoom: number;
  nowEpochSeconds?: number;
}

/**
 * The ring and its age label.
 *
 * Two layers rather than one because they are two encodings, and because the
 * text has to draw ABOVE the ring: a name under a mark is the one place this
 * pane's layer order is load-bearing rather than incidental.
 */
/** The ring and the age text, in draw order. A tuple rather than an array so
 *  a caller -- and a test -- can reach each layer's own props without a cast;
 *  ``GeoTrackLayers`` is typed the same way for the same reason. */
export type GeoAssetMarkLayers = [
  ScatterplotLayer<GeoAssetMarker>,
  IconLayer<GeoAssetMarker>,
  TextLayer<GeoAssetMarker>,
];

export function createGeoAssetMarkLayers({
  marks: allMarks,
  hiddenEntityIds = EMPTY_IDS,
  theme,
  fill,
  layerIdSuffix = "",
  onSelectEntity,
  modelMatrix,
  iconByType,
  iconAtlas,
  zoom,
  nowEpochSeconds = Date.now() / 1_000,
}: GeoAssetMarkLayerOptions): GeoAssetMarkLayers {
  const marks = allMarks.filter((mark) => !hiddenEntityIds.has(mark.entityId));
  const markers = groupGeoAssetMarks(marks, zoom);
  const labels = declutterGeoAssetLabels(markers, zoom, nowEpochSeconds);
  const markerRadius = geoIconRadiusPx(zoom);
  return [
    new ScatterplotLayer<GeoAssetMarker>({
      modelMatrix: modelMatrix as never,
      id: `${GEO_ASSET_MARK_BACKGROUND_LAYER_ID}${layerIdSuffix}`,
      data: markers,
      coordinateSystem: COORDINATE_SYSTEM.LNGLAT,
      getPosition: (marker) => marker.position,
      radiusUnits: "pixels",
      getRadius: markerRadius,
      filled: true,
      stroked: true,
      getFillColor: fill,
      getLineColor: ASSET_MARKER_OUTLINE[theme],
      getLineWidth: markerRadius >= 12 ? 3 : 2,
      lineWidthUnits: "pixels",
      billboard: true,
      parameters: GEO_OVERLAY_PARAMETERS,
      pickable: Boolean(onSelectEntity),
      onClick: onSelectEntity
        ? (info: { object?: GeoAssetMarker }) => {
            if (info.object) onSelectEntity(info.object.entityId, info.object);
          }
        : undefined,
    }),
    new IconLayer<GeoAssetMarker>({
      modelMatrix: modelMatrix as never,
      id: `${GEO_ASSET_MARK_LAYER_ID}${layerIdSuffix}`,
      data: iconAtlas
        ? markers.filter((mark) => iconByType.has(mark.entityType))
        : [],
      coordinateSystem: COORDINATE_SYSTEM.LNGLAT,
      getPosition: (mark) => mark.position,
      getIcon: (mark) => iconByType.get(mark.entityType) ?? "",
      getColor: ASSET_MARKER_ICON,
      getSize: Math.round(markerRadius * 1.25),
      // ``null`` is deck's own "no image"; ``undefined`` goes to the texture
      // loader and throws inside the draw pass, freezing every mark at its
      // last frame and killing picking. A type with no declared icon lands here.
      iconAtlas: (iconAtlas?.image ?? null) as never,
      iconMapping: iconAtlas?.mapping ?? {},
      visible: iconAtlas !== null,
      sizeUnits: "pixels",
      // Camera-facing and depth-free, exactly like every other mark in this
      // pane; see ``geoDepth``. The mark stands on the road surface the trail
      // was sampled onto.
      billboard: true,
      parameters: GEO_OVERLAY_PARAMETERS,
      pickable: Boolean(onSelectEntity),
      onClick: onSelectEntity
        ? (info: { object?: GeoAssetMarker }) => {
            if (info.object) onSelectEntity(info.object.entityId, info.object);
          }
        : undefined,
    }),
    new TextLayer<GeoAssetMarker>({
      modelMatrix: modelMatrix as never,
      id: `${GEO_ASSET_LABEL_LAYER_ID}${layerIdSuffix}`,
      data: labels,
      coordinateSystem: COORDINATE_SYSTEM.LNGLAT,
      getPosition: (mark) => mark.position,
      getText: (marker) => assetMarkerLabel(marker, nowEpochSeconds),
      getColor: GEO_ASSET_LABEL_INK,
      getSize: ASSET_LABEL_FONT_SIZE,
      getPixelOffset: [0, -(markerRadius + 7)],
      sizeUnits: "pixels",
      fontFamily: LABEL_FONT_FAMILY,
      characterSet: "auto",
      // THE HALO IS NOT OPTIONAL, and it is the fix that mattered most from
      // the live run. Without it the age competed with street names, which at
      // city zoom are the same weight and darker -- so the one thing this mark
      // actually asserts was the least readable thing on screen. The facility
      // labels solved this long ago and this borrows their settings verbatim
      // rather than re-deriving them: an SDF font, a field wide enough to
      // carry the outline, and the theme's own halo colour.
      fontSettings: GEO_ASSET_LABEL_FONT_SETTINGS,
      outlineWidth: Math.min(ASSET_LABEL_OUTLINE_WIDTH, 2),
      outlineColor: GEO_ASSET_LABEL_HALO[theme],
      background: true,
      getBackgroundColor: GEO_ASSET_LABEL_BACKGROUND,
      backgroundPadding: [6, 4],
      getTextAnchor: "middle",
      getAlignmentBaseline: "bottom",
      billboard: true,
      parameters: GEO_OVERLAY_PARAMETERS,
      pickable: Boolean(onSelectEntity),
      onClick: onSelectEntity
        ? (info: { object?: GeoAssetMarker }) => {
            if (info.object) onSelectEntity(info.object.entityId, info.object);
          }
        : undefined,
    }),
  ];
}
