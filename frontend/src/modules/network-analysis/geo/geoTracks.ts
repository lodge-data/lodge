import { defineText, localizeText } from "@/lib/i18n";
/**
 * Observations stay discrete. Only supplied geometry can form a path, and
 * only a planned route with explicit vertex times can animate. The GPU takes
 * float32 seconds relative to the replay window to preserve sub-minute motion.
 * Keep scene arrays stable across frames to avoid re-uploading layer buffers.
 */

import { COORDINATE_SYSTEM } from "@deck.gl/core";
import { assets, routes, positionAt } from "@lodge-labs/maps/layers";
import type { PathLayer, ScatterplotLayer } from "@deck.gl/layers";
import { TripsLayer } from "@deck.gl/geo-layers";

import type { GeoTheme } from "./geoBasemap";
import { GEO_OVERLAY_PARAMETERS } from "./geoDepth";
import type {
  GeoTrackProvenance,
  GeoTrackResponse,
  GeoTracksResult,
} from "./geoTracksApi";

export const GEO_TRACK_TRAIL_LAYER_ID = "network-geo-track-trail";
export const GEO_TRACK_CONTEXT_LAYER_ID = "network-geo-track-context";
export const GEO_TRACK_FIXES_LAYER_ID = "network-geo-track-fixes";
export const GEO_TRACK_SUPPLIED_LAYER_ID = "network-geo-track-supplied";

export const OBSERVED_TRACK_LABEL = defineText("Observed (breadcrumbs)");
export const SUPPLIED_TRACK_LABEL = defineText("Supplied path (source)");
export const PLANNED_TRACK_LABEL = defineText("Approved plan (road-backed)");

/** Longitude/latitude, optionally carrying absolute ground elevation in metres. */
export type GeoTrackPosition = [number, number] | [number, number, number];

/**
 * How long the animated trail lingers behind the playhead, in seconds of the
 * data's own clock. Long enough to read as motion, short enough that a
 * multi-day replay does not become one solid line.
 */
export const GEO_TRACK_TRAIL_SECONDS = 900;

/**
 * Stated for both themes, because "legible" is a claim about what is
 * underneath. Same discipline as ``GEO_EVIDENCE_PALETTE``: the supplied path is
 * the calm, settled mark and the observed one is the higher-contrast mark the
 * analyst has to interpret, and the warm/cool split survives the common colour
 * vision deficiencies as a luminance difference even before the fix markers do.
 */
export interface GeoTrackPalette {
  observed: [number, number, number, number];
  supplied: [number, number, number, number];
  planned: [number, number, number, number];
  /** The whole-track context line, deliberately faint. */
  context: [number, number, number, number];
  /** An asset whose last fix is older than the trail window.
   *
   *  Its own entry rather than reusing ``context``, which it did until the
   *  live run: the two were indistinguishable at a glance, and because a
   *  seeded fleet -- and any real fleet outside working hours -- is mostly
   *  stale, EVERY mark drew at the faintest weight on the map. Stale is the
   *  common state, so it cannot be the quietest thing on screen. Fully
   *  opaque and neutral: unmistakably not the live amber, and unmistakably
   *  present. */
  staleAsset: [number, number, number, number];
}

export const GEO_TRACK_PALETTE: Record<GeoTheme, GeoTrackPalette> = {
  dark: {
    observed: [251, 176, 52, 255],
    supplied: [125, 211, 252, 235],
    planned: [56, 189, 248, 255],
    context: [251, 176, 52, 155],
    staleAsset: [203, 213, 225, 255],
  },
  light: {
    observed: [180, 83, 9, 255],
    supplied: [2, 132, 199, 240],
    planned: [2, 132, 199, 255],
    context: [180, 83, 9, 165],
    staleAsset: [51, 65, 85, 255],
  },
};

/** One source record's breadcrumbs for one entity, normalized for the GPU. */
export interface GeoTrackTrail {
  entityId: string;
  entityName: string;
  entityType: string;
  /** Identifies the SOURCE. Two trails on one entity are two source records
   *  (two vessels' breadcrumbs), never one interleaved path. */
  sourceKey: string;
  provenance: "observed" | "planned";
  /** ``[lon, lat, elevation?]`` per observation, in time order. */
  path: GeoTrackPosition[];
  /** Seconds RELATIVE to the window start, one per vertex of ``path``. Never
   *  absolute epochs -- see the module docstring. */
  timestamps: number[];
  /** Absolute epoch seconds, kept off the GPU. Playback interpolation and
   *  tooltips need real instants; the shader must never see one. */
  epochSeconds: number[];
}

/** One drawable geometry with a stated provenance. */
export interface GeoTrackPathFeature {
  entityId: string;
  sourceKey: string;
  provenance: GeoTrackProvenance;
  path: GeoTrackPosition[];
}

export interface GeoTrackScene {
  /** Epoch seconds of the replay window, the origin every relative timestamp
   *  is measured from. */
  windowStartEpochSeconds: number;
  windowEndEpochSeconds: number;
  trails: GeoTrackTrail[];
  /** Source-supplied road geometry. Drawn instead of nothing, never instead of
   *  the breadcrumbs: both are true and they are different claims. */
  suppliedPaths: GeoTrackPathFeature[];
  /** Every observation across every trail, flattened. Built here rather than in
   *  the layer factory because deck.gl compares layer data BY REFERENCE, and a
   *  fresh array per animation frame re-uploads the whole buffer every tick. */
  fixes: GeoTrackFix[];
  /** Coordinates whose source declares a valid-time interval. Unlike GPS
   * fixes, these are effective states and are never extrapolated or joined. */
  states?: GeoTrackState[];
  /** Entities that could not be answered in full, with the reason. The pane
   *  must say so -- an over-budget track drawn as empty is indistinguishable
   *  from an asset that never moved. */
  incomplete: GeoTrackIncomplete[];
  /** Observations dropped for being off the Earth, summed across every trail. */
  outOfRangePoints: number;
  /** Latitude/longitude observations that could not be paired without guessing. */
  unpairedPoints?: number;
}

/** One observation, as a drawable mark. */
export interface GeoTrackFix {
  entityId: string;
  entityName: string;
  entityType: string;
  sourceKey: string;
  position: GeoTrackPosition;
  epochSeconds: number;
}

export interface GeoTrackState extends GeoTrackFix {
  validUntilEpochSeconds: number | null;
  latitudeObservationId: string;
  longitudeObservationId: string;
}

export interface GeoTrackIncomplete {
  entityId: string;
  status: GeoTrackResponse["status"];
  pointCount: number;
  suggestedGranularity: GeoTrackResponse["suggested_granularity"];
}

function epochSeconds(iso: string): number {
  return Date.parse(iso) / 1000;
}

/**
 * Normalize one response into GPU-ready arrays. Call once per response.
 *
 * Points arriving out of order would draw a path that doubles back, so each
 * trail is sorted by timestamp. Unparseable instants and single-point trails
 * are dropped: one position is not a path, and drawing a zero-length line puts
 * a mark on the map that says "route" about a single fix.
 */
export function buildGeoTrackScene(result: GeoTracksResult): GeoTrackScene {
  const windowStartEpochSeconds = epochSeconds(result.start);
  const windowEndEpochSeconds = epochSeconds(result.end);
  const trails: GeoTrackTrail[] = [];
  const suppliedPaths: GeoTrackPathFeature[] = [];
  const fixes: GeoTrackFix[] = [];
  const states: GeoTrackState[] = [];
  const incomplete: GeoTrackIncomplete[] = [];
  let outOfRangePoints = 0;
  let unpairedPoints = 0;

  for (const track of result.tracks) {
    if (track.status !== "ok" && !track.planned_segments?.length) {
      incomplete.push({
        entityId: track.entity_id,
        status: track.status,
        pointCount: track.point_count,
        suggestedGranularity: track.suggested_granularity,
      });
    }
    for (const segment of track.status === "ok" ? track.segments : []) {
      outOfRangePoints += segment.out_of_range_points;
      unpairedPoints += segment.unpaired_points ?? 0;
      const observations = segment.points
        .map(([timestamp, lon, lat]) => ({
          epoch: epochSeconds(timestamp),
          lon,
          lat,
        }))
        .filter((observation) => Number.isFinite(observation.epoch))
        .sort((left, right) => left.epoch - right.epoch);
      const sourceKey =
        segment.source_kind === "native"
          ? `native:${segment.source_id ?? "observations"}:${segment.identity_filter_key}`
          : `${segment.datatable_id}:${segment.identity_filter_key}`;
      for (const observation of observations) {
        fixes.push({
          entityId: track.entity_id,
          entityName: track.entity_name ?? track.entity_type,
          entityType: track.entity_type,
          sourceKey,
          position: [observation.lon, observation.lat],
          epochSeconds: observation.epoch,
        });
      }
      for (const point of segment.validity_points ?? []) {
        const validFrom = epochSeconds(point.valid_from);
        const validUntil = point.valid_to ? epochSeconds(point.valid_to) : null;
        if (!Number.isFinite(validFrom)) continue;
        states.push({
          entityId: track.entity_id,
          entityName: track.entity_name ?? track.entity_type,
          entityType: track.entity_type,
          sourceKey,
          position: [point.lon, point.lat],
          epochSeconds: validFrom,
          validUntilEpochSeconds:
            validUntil !== null && Number.isFinite(validUntil)
              ? validUntil
              : null,
          latitudeObservationId: point.latitude_observation_id,
          longitudeObservationId: point.longitude_observation_id,
        });
      }
      for (const path of segment.paths) {
        if (path.coordinates.length < 2) continue;
        suppliedPaths.push({
          entityId: track.entity_id,
          sourceKey: `${segment.datatable_id}:${segment.identity_filter_key}`,
          provenance: path.provenance,
          path: path.coordinates,
        });
      }
    }
    for (const segment of track.planned_segments ?? []) {
      const positions = segment.points
        .map(([timestamp, lon, lat]) => ({
          epoch: epochSeconds(timestamp),
          lon,
          lat,
        }))
        .filter((point) => Number.isFinite(point.epoch))
        .sort((left, right) => left.epoch - right.epoch);
      if (positions.length < 2) continue;
      trails.push({
        entityId: track.entity_id,
        entityName: track.entity_name ?? track.entity_type,
        entityType: track.entity_type,
        sourceKey: `planned:${segment.plan_id}`,
        provenance: "planned",
        path: positions.map((point) => [point.lon, point.lat]),
        timestamps: positions.map(
          (point) => point.epoch - windowStartEpochSeconds,
        ),
        epochSeconds: positions.map((point) => point.epoch),
      });
    }
  }

  return {
    windowStartEpochSeconds,
    windowEndEpochSeconds,
    trails,
    suppliedPaths,
    fixes,
    states,
    incomplete,
    outOfRangePoints,
    unpairedPoints,
  };
}

/**
 * Put trajectory vertices on MapLibre's actual terrain surface.
 *
 * A camera-centre elevation is only a flat fallback plane. At pitch, lifting a
 * whole route to that plane creates parallax: valid road geometry appears to
 * cut across the neighbouring buildings. Sampling each stored road vertex
 * once keeps the line and its moving asset on the same local surface as the
 * basemap without rebuilding GPU buffers on every animation frame.
 */
export function elevateGeoTrackScene(
  scene: GeoTrackScene,
  elevationAt: (position: [number, number]) => number,
): GeoTrackScene {
  const elevate = (position: GeoTrackPosition): GeoTrackPosition => {
    const elevation = elevationAt([position[0], position[1]]);
    return Number.isFinite(elevation)
      ? [position[0], position[1], elevation]
      : [position[0], position[1]];
  };
  return {
    ...scene,
    trails: scene.trails.map((trail) => ({
      ...trail,
      path: trail.path.map(elevate),
    })),
    suppliedPaths: scene.suppliedPaths.map((feature) => ({
      ...feature,
      path: feature.path.map(elevate),
    })),
    fixes: scene.fixes.map((fix) => ({
      ...fix,
      position: elevate(fix.position),
    })),
    states: (scene.states ?? []).map((state) => ({
      ...state,
      position: elevate(state.position),
    })),
  };
}

/**
 * A TUPLE, not an array. The four layers have four different prop shapes, and
 * an array type collapses them to a union where nothing but ``LayerProps`` is
 * reachable -- which means a caller (or a test) cannot see ``currentTime`` on
 * the trail without a cast that would also hide a real mistake.
 */
export type GeoTrackLayers = [
  PathLayer<GeoTrackTrail>,
  PathLayer<GeoTrackPathFeature>,
  ScatterplotLayer<GeoTrackFix>,
  TripsLayer<GeoTrackTrail>,
];

export interface GeoTrackLayerArgs {
  scene: GeoTrackScene;
  theme: GeoTheme;
  /** Playhead as ABSOLUTE epoch seconds. Converted to the window-relative
   *  clock here, in float64, before it ever reaches the shader. */
  atEpochSeconds: number;
  trailSeconds?: number;
  /** The pane's ground matrix; see ``geoElevation``. */
  modelMatrix?: readonly number[];
}

function routeColor(palette: GeoTrackPalette) {
  return (trail: GeoTrackTrail) =>
    trail.provenance === "planned" ? palette.planned : palette.context;
}

const routeColors = {
  light: routeColor(GEO_TRACK_PALETTE.light),
  dark: routeColor(GEO_TRACK_PALETTE.dark),
};

/**
 * The four layers, in draw order: approved route context, source-supplied road
 * geometry, discrete observation fixes, and animated approved routes. Raw
 * fixes never enter either line layer.
 */
export function buildGeoTrackLayers({
  scene,
  theme,
  atEpochSeconds,
  trailSeconds = GEO_TRACK_TRAIL_SECONDS,
  modelMatrix,
}: GeoTrackLayerArgs): GeoTrackLayers {
  const palette = GEO_TRACK_PALETTE[theme];
  const currentTime = atEpochSeconds - scene.windowStartEpochSeconds;
  const overlay = {
    modelMatrix: modelMatrix as never,
    parameters: GEO_OVERLAY_PARAMETERS,
  };
  return [
    routes({
      ...overlay,
      id: GEO_TRACK_CONTEXT_LAYER_ID,
      data: scene.trails,
      color: routeColors[theme],
      width: 1.4,
      pickable: false,
    }),
    routes({
      ...overlay,
      id: GEO_TRACK_SUPPLIED_LAYER_ID,
      data: scene.suppliedPaths,
      color: palette.supplied,
      pickable: false,
    }),
    assets({
      ...overlay,
      id: GEO_TRACK_FIXES_LAYER_ID,
      data: scene.fixes,
      color: palette.observed,
      radius: 1.8,
    }),
    new TripsLayer<GeoTrackTrail>({
      ...overlay,
      id: GEO_TRACK_TRAIL_LAYER_ID,
      // Only plans animate. An observed history line joins dated places and
      // is complete at every instant; sweeping a head along it would invent
      // a journey between two addresses.
      data: scene.trails.some((trail) => trail.provenance !== "planned")
        ? scene.trails.filter((trail) => trail.provenance === "planned")
        : scene.trails,
      coordinateSystem: COORDINATE_SYSTEM.LNGLAT,
      getPath: (trail) => trail.path,
      // Window-relative seconds. Absolute epochs here quantize the whole
      // replay to ~128-second steps in the shader's float32 interpolation.
      getTimestamps: (trail) => trail.timestamps,
      getColor: palette.planned,
      getWidth: 2,
      widthUnits: "pixels",
      widthMinPixels: 2,
      currentTime,
      trailLength: trailSeconds,
      capRounded: true,
      jointRounded: true,
    }),
  ];
}

export function geoTrackPosition(
  trail: GeoTrackTrail,
  atEpochSeconds: number,
): GeoTrackPosition | null {
  return positionAt(trail.path, trail.epochSeconds, atEpochSeconds);
}

export interface GeoTrackLegendEntry {
  id: GeoTrackProvenance;
  label: string;
  color: [number, number, number, number];
  /** How the line reads, so the legend teaches the encoding rather than only
   *  naming a colour. */
  shapeLabel: string;
  count: number;
}

/**
 * Legend entries for the classes actually on screen.
 *
 * A class with nothing drawn is omitted rather than shown at zero: a legend
 * naming "Supplied path" over a map with none invites reading the solid-looking
 * observed line as one.
 */
export function geoTrackLegend(
  scene: GeoTrackScene,
  theme: GeoTheme,
): GeoTrackLegendEntry[] {
  const palette = GEO_TRACK_PALETTE[theme];
  const entries: GeoTrackLegendEntry[] = [];
  if (scene.trails.length > 0) {
    const planned = scene.trails.filter(
      (trail) => trail.provenance === "planned",
    );
    if (planned.length > 0) {
      entries.push({
        id: "planned",
        label: localizeText(PLANNED_TRACK_LABEL),
        color: palette.planned,
        shapeLabel: localizeText(defineText("Solid scheduled road path")),
        count: planned.length,
      });
    }
    const observed = scene.trails.length - planned.length;
    if (observed > 0) {
      entries.push({
        id: "observed",
        label: localizeText(OBSERVED_TRACK_LABEL),
        color: palette.context,
        shapeLabel: localizeText(defineText("Faint line between dated places")),
        count: observed,
      });
    }
  }
  if (scene.suppliedPaths.length > 0) {
    entries.push({
      id: "supplied",
      label: localizeText(SUPPLIED_TRACK_LABEL),
      color: palette.supplied,
      shapeLabel: localizeText(defineText("Solid road geometry")),
      count: scene.suppliedPaths.length,
    });
  }
  return entries;
}
