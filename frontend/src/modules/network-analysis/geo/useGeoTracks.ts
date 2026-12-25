/**
 * Observed motion, fetched for the assets on screen that actually move.
 *
 * Everything below this hook already existed -- the reader, the route, the
 * scene builder, the layers, the legend -- and none of it was ever connected to
 * the canvas, so the feature had never drawn a line. This is the wire.
 *
 * Which entities are asked about is decided by the ontology; see
 * ``useGeoTrackEntities``.
 *
 * IDS, NEVER A VIEWPORT. The route takes entity ids on purpose -- a path
 * intersects far more boxes than a point does, so "which assets crossed this
 * box" is a stronger positional oracle than region-select and the shape cannot
 * be answered against a policy. Nothing here may quietly reintroduce one by
 * deriving the request from the camera.
 *
 * LOSING THIS MUST NOT COST THE MAP, the same stance the icons take: a failed
 * or forbidden tracks read leaves the trails empty and every other layer
 * untouched. A pane that cannot draw a trajectory still draws the facilities.
 */

import { recordedTrackDomain, type RecordedTimeDomain } from "./geoRecordedTime";
import { mergeProjectedScene } from "./mergeProjectedScene";
import { useEffect, useMemo, useRef, useState } from "react";
import * as tablerIcons from "@tabler/icons-react";

import { extractErrorMessage } from "@/api/response";
import type { Layer } from "@deck.gl/core";
import { defineSourceText } from "@/lib/i18n";

import type { GeoTheme } from "./geoBasemap";
import { geoTemporalWindowKey, type GeoTemporalSelection } from "./geoTemporal";
import {
  type GeoTrackPosition,
  type GeoTrackScene,
  buildGeoTrackLayers,
  buildGeoTrackScene,
  elevateGeoTrackScene,
  geoTrackLegend,
} from "./geoTracks";
import {
  geoEntitiesAbsentAt,
  buildGeoAssetMarks,
  createGeoAssetMarkLayers,
  entitiesMarkedAtPlacement,
  marksAwayFromPlacement,
  type GeoAssetMark,
  type GeoAssetMarker,
} from "./geoAssetMarks";
import type { GeoAssetMarkFill } from "./geoAssetMarkKey";
import {
  drawGeoIconAtlas,
  geoIconAtlasKey,
  tablerIconNodeSet,
} from "./geoIconAtlas";
import {
  fetchGeoTracksWithGranularityFallback,
  type GeoTracksResult,
} from "./geoTracksApi";
import {
  interleaveGeoTrackEntityChunks,
  mergeGeoTrackResults,
} from "./geoTrackRequests";
import { useGeoTrackEntities } from "./useGeoTrackEntities";
import { buildGeoHistory } from "./geoHistory";
import {
  GEO_TEMPORAL_MAX_WINDOW_SECONDS,
  selectionForRecentWindow,
} from "./geoTemporal";

/** A track read opens one source scan per entity. Keep each HTTP request small
 *  enough to return useful vehicles quickly instead of hiding every vehicle
 *  behind the slowest member of a large moving-type batch. */
const TRACK_ENTITY_CHUNK_SIZE = 4;
/** All time is one history read, not a feed: fewer, larger requests beat
 *  fifty small ones each opening a century-wide scan. */
const HISTORY_ENTITY_CHUNK_SIZE = 25;
// The API's synchronous source scans hold a database session. One worker keeps
// live refresh bounded even when a reporting feed advances while a read is in
// flight; fairness comes from the interleaved request order below.
const TRACK_REQUEST_CONCURRENCY = 1;

/** Identity/type discovery is metadata, not telemetry. Refresh it on a bounded
 * revision cadence; track payloads still refresh on every revision. This keeps
 * new vehicles discoverable without aborting active historical reads each time
 * an existing vehicle reports a fix. */
const LIVE_DISCOVERY_REVISION_BUCKET = 6;
const LIVE_TRACK_TAIL_SECONDS = 3_600;
const GEO_EARLIER_PLACE_LAYER_SUFFIX = "-earlier-places";

export interface UseGeoTracksArgs {
  projectId: string;
  theme: GeoTheme;
  /** Off until the pane has a geographic artifact. */
  enabled: boolean;
  /** Resolve data for diagnostics even before a projection exists, but only
   * construct deck.gl layers when the map has a drawable graph surface. */
  drawLayers?: boolean;
  /** The pane's visible replay question. Window changes refetch; playhead
   *  changes only the layer clock and never repeat the read. */
  temporal: GeoTemporalSelection;
  /** Live windows move on each ping. Keep their read alive and coalesce pings
   *  while replay windows retain exact start/end request identity. */
  live: boolean;
  /** All time: every place an entity has been, each with its dates, instead
   *  of where it was at the playhead. Reads the whole allowed history rather
   *  than the replay window, and never follows live. */
  allTime?: boolean;
  onRecordedTimeDomain?: (domain: RecordedTimeDomain | null) => void;
  /** Whether movement trails are drawn at all. Off leaves the marks and the
   *  history read in place and returns no trail layers and no trail legend. */
  showTrails?: boolean;
  /** Where the scene already places each entity, as a position key. A mark
   *  on that same coordinate is not drawn: the placed dot owns it, with the
   *  same labels, fan-out and card as every other placed entity. */
  placedPositionKeys: ReadonlyMap<string, string>;
  /** Whether the scene draws this entity as a dot right now. At one instant
   *  the history's position for such an entity goes to the scene
   *  (``scenePositions``); an entity the scene cannot draw, a moving asset
   *  with no placement row or a node the instant's filters hide, keeps its
   *  mark. Absent, nothing is absorbed. */
  sceneDraws?: (entityId: string) => boolean;
  /** Entities the pane's filters hide. A hidden entity has no mark and no
   *  position at any time: the history is a where, the filters are a who. */
  hiddenEntityIds?: ReadonlySet<string>;
  /** Selecting a moving asset opens the same detail panel a facility does.
   *  Absent leaves the marks unpickable, which is what keeps them from
   *  swallowing a click meant for something underneath. */
  onSelectEntity?: (entityId: string, marker: GeoAssetMarker) => void;
  /** The pane's ground matrix. Trails and asset marks take the same one the
   *  discs do, or they sit a whole scene plane below them. */
  modelMatrix?: readonly number[];
  /** Local terrain sampler. When present, every road vertex carries its own
   *  absolute elevation and the flat camera-centre matrix is not used. */
  elevationAt?: (position: [number, number]) => number;
  /** Changes only when the terrain source becomes usable. This lets an early
   *  zero-elevation scene be sampled once more after DEM tiles arrive without
   *  tying route construction to ordinary camera movement. */
  elevationRevision?: number;
  /** The colour each mark wears, shared with the spiderfy fan and the key so
   *  a dated place reads as its entity everywhere. */
  markFill: GeoAssetMarkFill;
  /** Entity type to its declared symbol, shared with the placed marks. */
  iconByType: ReadonlyMap<string, string>;
  /** Current map zoom, used only for screen-space marker grouping. */
  zoom: number;
  refreshToken?: number;
  /** Non-mutating future trajectories layered onto the scheduled baseline.
   *  A projected resource replaces its baseline route; unrelated scheduled
   *  resources remain in the same scene and on the same playhead. */
  projectedScene?: GeoTrackScene | null;
}

export interface GeoTracksState {
  /** Historical trail layers stay below static objects. */
  trailLayers: Layer[];
  /** Current asset symbols stay above facilities so they remain visible and
   *  clickable inside a dense site cluster. */
  markLayers: Layer[];
  /** Legend rows, so the pane can say which line means observed and which
   *  means the source's own road geometry. */
  legend: ReturnType<typeof geoTrackLegend>;
  /** Assets asked about, and assets that came back with a path. Reported
   *  because "no trajectories" and "these assets do not move" are different
   *  answers and only one of them is a gap. */
  requested: number;
  withTracks: number;
  unpairedPoints: number;
  /** Why the last read failed, in the server's words, or null after a read
   *  that answered. "0 of 142 resolved" is not a diagnosis; "replay window
   *  must be at most 366 days" is one, and this is the only place it can
   *  surface, because the read itself must stay silent for the map's sake. */
  readError: string | null;
  /** The marks drawn at the pane's playhead (or the history's places), after
   *  the ones a placed dot already covers are dropped. What spiderfy stacks. */
  marks: GeoAssetMark[];
  /** Entity ids drawn as MARKS rather than by the scene: the all-time view,
   *  where an entity has several places and only marks can show them all.
   *  Static placement layers suppress these ids or one person/vehicle is
   *  rendered twice: once at its home/origin and once on the road. At one
   *  instant this is empty, see ``scenePositions``. */
  positionedEntityIds: ReadonlySet<string>;
  /** At one instant, where the history puts each entity, for the scene to
   *  draw in place of its stored placement. The scene is then the world at
   *  that time in every mode; nothing is drawn as a second, amber dot. Empty
   *  in all time. */
  scenePositions: ReadonlyMap<string, GeoTrackPosition>;
  /** Entities whose earliest dated place in the read window is later than the
   *  playhead. The scene hides them rather than drawing a stored placement the
   *  data does not support then. Empty in all time. */
  absentEntityIds: ReadonlySet<string>;
  /** Entities the history positions at the playhead, by either route. */
  positionedCount: number;
  /** Rebuild only the time-dependent track layers for a display frame. The
   *  geographic canvas uses this outside React so a moving vehicle does not
   *  rerender the entire map workbench sixty times per second. ``hidden``
   *  are members of an open spiderfy fan, whose proxies stand in for them. */
  frameLayersAt:
    | ((
        atEpochSeconds: number,
        hidden?: ReadonlySet<string>,
      ) => {
        trailLayers: Layer[];
        markLayers: Layer[];
      })
    | null;
}

const EMPTY: GeoTracksState = {
  trailLayers: [],
  markLayers: [],
  legend: [],
  requested: 0,
  withTracks: 0,
  unpairedPoints: 0,
  readError: null,
  marks: [],
  positionedEntityIds: new Set(),
  scenePositions: new Map(),
  absentEntityIds: new Set(),
  positionedCount: 0,
  frameLayersAt: null,
};

export interface ScopedGeoTracksResult {
  scope: string;
  value: GeoTracksResult;
}

/** Retain the last complete answer only for the same project and entity set. */
export function geoTracksForScope(
  result: ScopedGeoTracksResult | null,
  scope: string,
): GeoTracksResult | null {
  return result?.scope === scope ? result.value : null;
}

export function useGeoTracks({
  projectId,
  theme,
  enabled,
  drawLayers = true,
  temporal,
  live: liveRequested,
  allTime = false,
  onRecordedTimeDomain,
  showTrails = true,
  placedPositionKeys,
  sceneDraws,
  hiddenEntityIds,
  onSelectEntity,
  modelMatrix,
  elevationAt,
  elevationRevision = 0,
  markFill,
  iconByType,
  zoom,
  refreshToken = 0,
  projectedScene = null,
}: UseGeoTracksArgs): GeoTracksState {
  const discoveryToken = Math.floor(
    refreshToken / LIVE_DISCOVERY_REVISION_BUCKET,
  );
  const { movingTypes, entityIds, entityGroups } = useGeoTrackEntities(
    projectId,
    enabled,
    discoveryToken,
  );
  const requestGroups = useMemo(
    () =>
      interleaveGeoTrackEntityChunks(
        entityGroups,
        allTime ? HISTORY_ENTITY_CHUNK_SIZE : TRACK_ENTITY_CHUNK_SIZE,
      ),
    [allTime, entityGroups],
  );
  // All time is a history question and never a live one: a feed that pings
  // would otherwise re-read a century on every ping.
  const live = liveRequested && !allTime;
  const idsKey = entityIds.join(",");
  const windowKey = allTime ? "all" : geoTemporalWindowKey(temporal);
  const requestScope = `${projectId}|${idsKey}`;
  const requestKey = `${projectId}|${idsKey}|${live ? "live" : windowKey}`;
  const latestTemporalRef = useRef(temporal);
  const latestRefreshRef = useRef(refreshToken);
  const requestRunningRef = useRef(false);
  const [requestedRefresh, setRequestedRefresh] = useState(refreshToken);

  useEffect(() => {
    latestTemporalRef.current = temporal;
    latestRefreshRef.current = refreshToken;
    // Do not restart an in-flight historical read for every live ping. The
    // reader can legitimately take longer than a source's reporting interval;
    // aborting on every invalidation otherwise guarantees that no answer ever
    // reaches the map. Its completion loop below catches up once, directly to
    // the newest revision, without queuing one request per missed ping.
    if (!requestRunningRef.current) setRequestedRefresh(refreshToken);
  }, [refreshToken, temporal]);

  const [result, setResult] = useState<ScopedGeoTracksResult | null>(null);
  const [readError, setReadError] = useState<{
    scope: string;
    message: string;
  } | null>(null);

  useEffect(() => {
    if (entityIds.length === 0) return;
    const controller = new AbortController();
    requestRunningRef.current = true;
    let servedRefresh = requestedRefresh;
    void (async () => {
      try {
        do {
          servedRefresh = latestRefreshRef.current;
          // All time reads the widest history the server answers, ending now.
          const currentTemporal =
            (allTime &&
              selectionForRecentWindow(
                latestTemporalRef.current,
                GEO_TEMPORAL_MAX_WINDOW_SECONDS,
              )) ||
            latestTemporalRef.current;
          const readStartEpochSeconds = live
            ? Math.max(
                currentTemporal.startEpochSeconds,
                currentTemporal.endEpochSeconds - LIVE_TRACK_TAIL_SECONDS,
              )
            : currentTemporal.startEpochSeconds;
          let nextGroupIndex = 0;
          const readNextGroup = async (): Promise<void> => {
            while (!controller.signal.aborted) {
              const group = requestGroups[nextGroupIndex];
              nextGroupIndex += 1;
              if (!group) return;
              const value = await fetchGeoTracksWithGranularityFallback({
                projectId,
                entityIds: group,
                start: new Date(readStartEpochSeconds * 1_000).toISOString(),
                end: new Date(
                  currentTemporal.endEpochSeconds * 1_000,
                ).toISOString(),
                signal: controller.signal,
              });
              if (controller.signal.aborted) return;
              setReadError((current) => (current ? null : current));
              setResult((current) => ({
                scope: requestScope,
                value: mergeGeoTrackResults(
                  current?.scope === requestScope ? current.value : null,
                  value,
                ),
              }));
            }
          };
          await Promise.all(
            Array.from(
              {
                length: Math.min(
                  TRACK_REQUEST_CONCURRENCY,
                  requestGroups.length,
                ),
              },
              () => readNextGroup(),
            ),
          );
        } while (
          !controller.signal.aborted &&
          servedRefresh !== latestRefreshRef.current
        );
      } catch (reason) {
        // Keep the last complete answer for this entity set. In live mode the
        // window advances before its replacement read settles; clearing here
        // makes every vehicle disappear between pings. Its dated last-known
        // position is more truthful than an empty scene fabricated from a
        // failed or still-loading request. The failure itself is kept, not
        // the scene: a pane that reports "none resolved" over a rejected
        // request sends the operator to fix a binding that is fine.
        if (!controller.signal.aborted) {
          const message = extractErrorMessage(
            reason,
            defineSourceText("The location history request failed."),
          );
          // Same object while the failure repeats: a live feed that keeps
          // failing must not re-render the canvas on every ping.
          setReadError((current) =>
            current?.scope === requestScope && current.message === message
              ? current
              : { scope: requestScope, message },
          );
        }
      } finally {
        requestRunningRef.current = false;
        if (
          !controller.signal.aborted &&
          servedRefresh !== latestRefreshRef.current
        ) {
          setRequestedRefresh(latestRefreshRef.current);
        }
      }
    })();
    return () => {
      controller.abort();
      requestRunningRef.current = false;
    };
    // ``entityIds`` is rebuilt per render; ``idsKey`` is what actually changes.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [
    allTime,
    idsKey,
    live,
    projectId,
    requestKey,
    requestGroups,
    requestScope,
    requestedRefresh,
  ]);

  // Stale-while-refresh is scoped to the exact project + entity set. A window
  // shift retains the complete previous scene; a project/filter change does
  // not leak or draw entities from the old question.
  const active = geoTracksForScope(result, requestScope);
  const activeReadError =
    readError?.scope === requestScope ? readError.message : null;
  const observedScene: GeoTrackScene | null = useMemo(
    () => (active ? buildGeoTrackScene(active) : null),
    [active],
  );
  useEffect(() => {
    if (allTime) onRecordedTimeDomain?.(recordedTrackDomain(observedScene));
  }, [allTime, observedScene, onRecordedTimeDomain]);
  const trackScene = useMemo(
    () => mergeProjectedScene(observedScene, projectedScene),
    [observedScene, projectedScene],
  );
  const renderScene = useMemo(() => {
    // Reading the revision is intentional: it is a terrain-readiness signal,
    // not an input to the elevation math itself.
    void elevationRevision;
    return trackScene && elevationAt
      ? elevateGeoTrackScene(trackScene, elevationAt)
      : trackScene;
  }, [elevationAt, elevationRevision, trackScene]);
  // Every place, dated, joined in move order. Built from the elevated scene
  // the replay draws, so the two views can never disagree about the data.
  const history = useMemo(
    () => (allTime && renderScene ? buildGeoHistory(renderScene) : null),
    [allTime, renderScene],
  );

  const iconNames = useMemo(
    () =>
      [
        ...new Set(
          [...movingTypes].map((type) => iconByType.get(type)).filter(Boolean),
        ),
      ]
        .map(String)
        .sort(),
    [iconByType, movingTypes],
  );
  const iconKey = geoIconAtlasKey(iconNames);
  const iconAtlas = useMemo(() => {
    if (iconNames.length === 0) return null;
    try {
      const nodes = tablerIconNodeSet(
        iconNames,
        tablerIcons as unknown as Record<string, unknown>,
      );
      return drawGeoIconAtlas({ names: iconNames, nodes });
    } catch {
      // The identity label remains; a bad icon declaration cannot hide a
      // moving asset or take its trail down with it.
      return null;
    }
    // The sorted set is the texture identity. Pans and playhead ticks reuse it.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [iconKey]);

  return useMemo(() => {
    if (
      !renderScene ||
      (renderScene.trails.length === 0 &&
        renderScene.fixes.length === 0 &&
        (renderScene.states?.length ?? 0) === 0 &&
        renderScene.suppliedPaths.length === 0)
    ) {
      return {
        ...EMPTY,
        requested: entityIds.length,
        readError: activeReadError,
      };
    }
    // In all time the marks are the history's places and the playhead is
    // irrelevant, so every frame is the same frame. The scene keeps the
    // history's observed trails so the context line and legend see them,
    // and the fixes are cleared so a dense feed is not also a bead of dots.
    const scene: GeoTrackScene = history
      ? {
          ...renderScene,
          trails: [...renderScene.trails, ...history.trails],
          fixes: [],
          states: [],
        }
      : renderScene;
    const drawnByScene = (mark: GeoAssetMark) => sceneDraws?.(mark.entityId) ?? false;
    const shown = (mark: GeoAssetMark) => !hiddenEntityIds?.has(mark.entityId);
    // The marks drawn as a layer: in all time every place an entity has
    // been; at one instant only the entities the scene is not drawing, since
    // the others are moved in the scene itself (``scenePositions``) and a
    // second, amber dot would say nothing the moved dot does not.
    const historyMarks = history ? history.marks.filter(shown) : null;
    const candidateMarksAt = (atEpochSeconds: number) =>
      historyMarks ??
      buildGeoAssetMarks({ scene, atEpochSeconds }).filter(
        (mark) => shown(mark) && !drawnByScene(mark),
      );
    const marksAt = (atEpochSeconds: number) =>
      marksAwayFromPlacement(candidateMarksAt(atEpochSeconds), placedPositionKeys);
    const markLayersFor = (
      marks: GeoAssetMark[],
      layerIdSuffix: string,
      fannedEntityIds?: ReadonlySet<string>,
    ): Layer[] =>
      marks.length === 0
        ? []
        : (createGeoAssetMarkLayers({
            marks,
            hiddenEntityIds: fannedEntityIds,
            theme,
            fill: markFill,
            layerIdSuffix,
            onSelectEntity,
            modelMatrix: elevationAt ? undefined : modelMatrix,
            iconByType,
            iconAtlas,
            zoom,
          }) as unknown as Layer[]);
    const buildFrame = (atEpochSeconds: number, fannedEntityIds?: ReadonlySet<string>) => {
      const marks = marksAt(atEpochSeconds);
      // In all time an earlier place is context. It draws with the trails,
      // beneath the dots of whoever is there now, never over them.
      const earlier = history ? marks.filter((mark) => mark.stale) : [];
      const current = history ? marks.filter((mark) => !mark.stale) : marks;
      return {
        trailLayers: [
          ...(showTrails
            ? (buildGeoTrackLayers({
                scene,
                theme,
                atEpochSeconds,
                modelMatrix: elevationAt ? undefined : modelMatrix,
              }) as unknown as Layer[])
            : []),
          ...markLayersFor(earlier, GEO_EARLIER_PLACE_LAYER_SUFFIX, fannedEntityIds),
        ],
        markLayers: markLayersFor(current, "", fannedEntityIds),
      };
    };
    // At one instant the history's answer is a position per entity. The ones
    // the scene draws go to it as positions (a mark on its stored placement
    // writes the same lon/lat back); the rest stay marks, see ``marksAt``.
    const instantMarks = history
      ? null
      : buildGeoAssetMarks({ scene, atEpochSeconds: temporal.playheadEpochSeconds }).filter(
          shown,
        );
    // Marks exist only as drawn layers. With the layers off (an aggregate
    // mode) nothing is marked, so nothing is suppressed or keyed for them;
    // the scene still gets its positions below.
    const playheadCandidates = drawLayers
      ? candidateMarksAt(temporal.playheadEpochSeconds)
      : [];
    const playheadMarks = marksAwayFromPlacement(playheadCandidates, placedPositionKeys);
    // An entity whose place coincides with its placed dot keeps the dot: that
    // place's mark was dropped in its favour.
    const keepsDot = entitiesMarkedAtPlacement(playheadCandidates, placedPositionKeys);
    const positionedEntityIds = new Set(
      playheadMarks
        .map((mark) => mark.entityId)
        .filter((entityId) => !keepsDot.has(entityId)),
    );
    const scenePositions = new Map<string, GeoTrackPosition>(
      (instantMarks ?? []).filter(drawnByScene).map((mark) => [mark.entityId, mark.position]),
    );
    const absentEntityIds = history
      ? new Set<string>()
      : geoEntitiesAbsentAt(scene, temporal.playheadEpochSeconds);
    const frame = drawLayers
      ? buildFrame(temporal.playheadEpochSeconds)
      : { trailLayers: [] as Layer[], markLayers: [] as Layer[] };
    // In all time every frame is this frame: nothing on it follows the
    // playhead, so the animation loop must not rebuild six layers per tick.
    const frameLayersAt = history
      ? (_at: number, hidden?: ReadonlySet<string>) =>
          hidden && hidden.size > 0 ? buildFrame(0, hidden) : frame
      : buildFrame;
    return {
      // Both the animated trail and the asset mark obey the pane's visible
      // playhead. `geoTrackPosition` returns null outside a source's observed
      // span rather than inventing a parked position before or after its feed.
      trailLayers: frame.trailLayers,
      // The asset marks are returned separately because the canvas draws them
      // after static facilities. A live bus underneath a facility cluster is
      // neither visible nor clickable even though its telemetry is healthy.
      markLayers: frame.markLayers,
      legend: drawLayers && showTrails ? geoTrackLegend(scene, theme) : [],
      requested: entityIds.length,
      withTracks: new Set([
        ...renderScene.trails.map((trail) => trail.entityId),
        ...renderScene.fixes.map((fix) => fix.entityId),
        ...(renderScene.states ?? []).map((state) => state.entityId),
        ...renderScene.suppliedPaths.map((path) => path.entityId),
      ]).size,
      unpairedPoints: renderScene.unpairedPoints ?? 0,
      readError: activeReadError,
      marks: playheadMarks,
      positionedEntityIds,
      scenePositions,
      absentEntityIds,
      positionedCount: instantMarks ? instantMarks.length : playheadMarks.length,
      frameLayersAt: drawLayers ? frameLayersAt : null,
    };
  }, [
    activeReadError,
    entityIds.length,
    history,
    placedPositionKeys,
    sceneDraws,
    hiddenEntityIds,
    drawLayers,
    showTrails,
    iconAtlas,
    iconByType,
    markFill,
    elevationAt,
    modelMatrix,
    onSelectEntity,
    temporal.playheadEpochSeconds,
    theme,
    renderScene,
    zoom,
  ]);
}
