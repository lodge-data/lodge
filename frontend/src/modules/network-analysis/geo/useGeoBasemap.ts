import { mapTheme, themedDocument } from "./geoCartography";
/**
 * The ground under the graph, and what to say when there is none.
 *
 * Split out of the canvas because it is a self-contained conversation with the
 * tile proxy -- which source, under which token, whether it answered, and
 * whether the style document it answered with is one this pane is willing to
 * load -- that the canvas only consumes the result of.
 *
 * TWO independently configured styles arrive here and the pane is deliberately
 * able to draw either without the other. The ground COVER is a published
 * cartographic style chosen by the theme; the ELEVATION is one style for both
 * themes. Each of the four combinations has to be a legible map plus a true
 * sentence rather than a broken one:
 *
 *   both         the basemap draped over terrain, buildings standing on it
 *   cover only   the basemap flat, which is every map before terrain existed
 *   terrain only nothing to draw on it, so the graticule and both notices
 *   neither      the graticule, which is what an unconfigured deployment gets
 *
 * The one arrangement that is NOT available is a fallback: nothing here
 * substitutes one style's tiles for another's, invents a surface where no
 * elevation source is configured, or reaches a tile host directly when the
 * proxy declines. A made-up landscape under real facilities would be a claim
 * about the world that no data supports, and a direct fetch would be the
 * disclosure the whole proxy exists to prevent.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { Layer, MapViewState } from "@deck.gl/core";

import {
  createGraticuleLayer,
  fetchBasemapConfig,
  graticuleLines,
  basemapUnavailableReason,
  BASEMAP_SOURCE_CHANGED_STATUS,
  basemapStyleForTheme,
  TERRAIN_BASEMAP_STYLE,
  type BasemapConfig,
  type BasemapUnavailableReason,
  type GeoTheme,
} from "./geoBasemap";
import { ApiRequestError } from "@/api/client";
import {
  basemapProjectPrefix,
  blankGeoStyle,
  basemapStylePrefix,
  loadAuditedGeoStyle,
  geoTerrainSource,
  prepareGeoStyle,
  styleBasemapLabels,
  type GeoPlaceLabelSize,
  type GeoPlaceLabels,
  type GeoStyleDocument,
  type GeoStyleSource,
} from "./geoMapStyle";
import { withGeoBuildings } from "./geoBuildings";
import { viewportBounds } from "./geoCoordinates";

export interface UseGeoBasemapArgs {
  projectId: string;
  theme: GeoTheme;
  /** A ground style chosen for this pane, or null for the theme's default. */
  basemapStyle: string | null;
  placeLabels: GeoPlaceLabels;
  placeLabelSize: GeoPlaceLabelSize;
  viewState: MapViewState;
  size: { width: number; height: number };
}

export interface GeoBasemap {
  /** True once both ground and elevation configuration have answered and the
   *  selected ground style has either loaded or definitively failed. MapLibre
   *  must not be constructed before this: starting it on the temporary blank
   *  style and then replacing that style once per async answer is a visible
   *  series of complete map loads, not progressive rendering. */
  ready: boolean;
  /** The style MapLibre is given: the published document, our elevation source
   *  and the extrusion layer -- or a blank one carrying nothing but a
   *  background, for a deployment that configures no ground. Never null: the
   *  map has to exist either way, because the camera and every mark the graph
   *  draws live inside it. */
  style: GeoStyleDocument;
  /** The prefix every request this map makes must sit under. */
  requestPrefix: string;
  /** A failed request the map made, by status and URL. This is the ONLY way
   *  the pane learns a tile's status now that MapLibre owns tile loading, and
   *  it carries two facts the pane cannot get anywhere else: a 410 means the
   *  deployment's source changed under an open pane and the configuration has
   *  to be reloaded, and a 403/409 means this style is not drawable at all. */
  onRequestFailed: (status: number, url: string) => void;
  /** The fallback grid, drawn only when the ground is not. */
  graticule: Layer | null;
  unavailable: BasemapUnavailableReason | null;
  /** The proxy's own sentence for the refusal, when it gave one. */
  unavailableDetail: string | null;
  /** Set when a style document arrived and was REFUSED by this client. Its own
   *  channel because it is not a deployment state an operator fixes by
   *  configuring something: it means the server sent a style still carrying a
   *  URL it did not rewrite, which is a bug in the proxy and a disclosure if
   *  the pane loaded it. */
  styleFault: string | null;
  /** Why the ground is flat, or null when it is not. Reported separately from
   *  the ground cover's own refusal because they are separate deployment
   *  decisions and an operator fixing one is not fixing the other. */
  terrainUnavailable: BasemapUnavailableReason | null;
  terrainUnavailableDetail: string | null;
}

/**
 * One style's configuration, its refusals and the prefetcher warming it.
 *
 * Both styles need the identical bookkeeping -- a config fetch keyed so a stale
 * answer cannot decide what the current question draws, a reason latched from a
 * tile status, a reload when the source changes under an open pane, and a
 * prefetch pass -- so they run one hook each rather than two copies of it. What
 * differs between them is only what gets built from the result.
 */
function useBasemapStyle(projectId: string, style: string) {
  // Bumped when the proxy says the deployment's tile source changed under this
  // open pane, which re-runs the configuration fetch below.
  const [configToken, setConfigToken] = useState(0);
  // Which basemap question is being asked. Everything the answers carry is
  // stamped with it and discarded at READ time when it no longer matches: a
  // config or a refusal that belongs to the previous theme or the previous
  // source must not decide what the current one draws, and clearing it in an
  // effect would be a render cascade for a fact that is already knowable here.
  const key = `${projectId}|${style}|${configToken}`;
  const [config, setConfig] = useState<{
    key: string;
    config: BasemapConfig;
  } | null>(null);
  // A reason observed on a TILE, as opposed to one the configuration stated.
  const [observedReason, setObservedReason] = useState<{
    key: string;
    reason: BasemapUnavailableReason;
  } | null>(null);

  const onUnavailable = useCallback(
    (reason: BasemapUnavailableReason) => {
      setObservedReason((previous) =>
        previous?.key === key ? previous : { key, reason },
      );
    },
    [key],
  );

  const onSourceChanged = useCallback(() => {
    setConfigToken((token) => token + 1);
  }, []);

  // Which source this style draws, learned from the proxy before a single tile
  // is requested. The token it answers with is in every tile URL, so an
  // operator's change of tile source changes the addresses the browser caches
  // under instead of being hidden behind a week of stale bytes.
  useEffect(() => {
    const controller = new AbortController();
    void fetchBasemapConfig(projectId, style, {
      signal: controller.signal,
    }).then((next) => {
      if (!controller.signal.aborted) setConfig({ key, config: next });
    });
    return () => controller.abort();
  }, [key, style, projectId]);

  const active = config?.key === key ? config.config : null;
  const tileReason = observedReason?.key === key ? observedReason.reason : null;
  const source = active?.source ?? null;
  const usable = source && !tileReason ? source : null;

  return {
    /** The token to draw with, or null when this style cannot be drawn. */
    source: usable,
    config: active,
    /** Whether the proxy has answered for the CURRENT question yet. A refusal
     *  is only reportable once it has: before the first answer arrives there
     *  is no reason, and treating that silence as one flashes a notice on
     *  every pane open. */
    answered: active !== null,
    // Only the configuration route carries a sentence, so a reason latched
    // from a tile status falls back to the static message for that reason.
    reason: tileReason ?? active?.reason ?? null,
    detail: tileReason ? null : (active?.detail ?? null),
    onUnavailable,
    onSourceChanged,
  };
}

/*
 * THERE IS NO COVER PREFETCH, and there cannot be one.
 *
 * The pass that used to live here composed ``{style}/{source}/{z}/{x}/{y}.pbf``
 * and claimed MapLibre would request the same addresses. It does not. A style
 * document's tiles are served through the ``/tiles/{path}`` catch-all, which
 * preserves the UPSTREAM path -- and OpenFreeMap's carries a dated version
 * segment (``planet/20260802_080001_pt/...``) that appears nowhere except
 * inside the TileJSON. Nothing can compose that address from configuration;
 * only the document knows it.
 *
 * So the pass warmed no cache. Every request it made 409'd, sixty per pane
 * open, against a rate budget shared with the map that was doing the real
 * work. Reconstructing it from the TileJSON would only duplicate the fetches
 * MapLibre already schedules around the viewport itself, which is why this is
 * a deletion rather than a repair.
 */

/** What the pane says when the ground style is a tile pyramid rather than a
 *  style document. Its own sentence because the fix is a different deployment
 *  variable from the one "no basemap is configured" points at. */
const TILE_TEMPLATE_FAULT =
  "This basemap style is configured as a tile template rather than a MapLibre style document, so there is no cartography to draw. Point its style variable at a published style.";

export function useGeoBasemap({
  projectId,
  theme,
  basemapStyle,
  placeLabels,
  placeLabelSize,
  viewState,
  size,
}: UseGeoBasemapArgs): GeoBasemap {
  const coverStyle = basemapStyleForTheme(theme, mapTheme(basemapStyle) ? null : basemapStyle);
  const cover = useBasemapStyle(projectId, coverStyle);
  const terrain = useBasemapStyle(projectId, TERRAIN_BASEMAP_STYLE);

  const coverSource = cover.source;
  const terrainMaxZoom = terrain.config?.maxZoom;
  const terrainTileSize = terrain.config?.tileSize;

  // --- the style document --------------------------------------------------
  // Fetched once per (project, style, source) and AUDITED before it is handed
  // to MapLibre. See ``geoMapStyle`` for why a style carrying an unrewritten
  // URL is refused rather than loaded: it would draw perfectly and talk to a
  // CDN, which is the one failure nobody would see.
  // The remainder that addresses the style document, from the configuration.
  // Its ABSENCE is a deployment state of its own: the style is configured as a
  // plain tile pyramid, which this pane cannot draw, because MapLibre needs a
  // document naming its own sources, glyphs and sprite.
  const coverStyleDocument = cover.config?.styleDocument ?? null;
  const styleKey = `${projectId}|${coverStyle}|${coverSource ?? ""}|${coverStyleDocument ?? ""}`;
  const [document, setDocument] = useState<{
    key: string;
    document: GeoStyleDocument | null;
    fault: string | null;
  } | null>(null);

  useEffect(() => {
    if (!coverSource) return;
    if (!coverStyleDocument) return;
    const controller = new AbortController();
    void loadAuditedGeoStyle(
      projectId,
      coverStyle,
      coverSource,
      coverStyleDocument,
      { signal: controller.signal },
    )
      .then((audited) => {
        if (controller.signal.aborted) return;
        setDocument({ key: styleKey, ...audited });
      })
      .catch((cause: unknown) => {
        if (controller.signal.aborted) return;
        // A style the server could not rewrite into anything drawable answers
        // 502 with a sentence saying so. It is NOT a transient failure and it
        // is not "no basemap configured" -- the deployment configured one and
        // every source in it was refused, most likely because the host it
        // names is not the one the allowlist permits. Surfaced with the
        // server's own words, because only the server knows which source went
        // and why.
        if (cause instanceof ApiRequestError) {
          setDocument({
            key: styleKey,
            document: null,
            fault:
              cause.detail ??
              "The basemap style could not be served. Showing coordinates only.",
          });
          return;
        }
        // Anything else -- a dropped connection, a parse failure -- is
        // reported through the same channel a refused tile is: the pane draws
        // the graticule and the cover's own reason.
        setDocument({ key: styleKey, document: null, fault: null });
        cover.onUnavailable("unreachable");
      });
    return () => controller.abort();
    // ``cover.onUnavailable`` is stable per question key; listing the whole
    // cover object would refetch the document on every render.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [coverSource, coverStyle, coverStyleDocument, projectId, styleKey]);

  // Across a STYLE change the pane keeps drawing the document it has, through
  // both round trips (config, then document), rather than dropping to the
  // blank style; a refused new style keeps the old ground under its fault
  // sentence. Never across a source change of the same style: that is the
  // 410 path, and re-drawing the old document would request tiles under the
  // token that just went, which 410s again, which would loop.
  const answeredDocument = document?.key === styleKey ? document.document : null;
  const lastDocumentRef = useRef<{ style: string; document: GeoStyleDocument } | null>(null);
  if (answeredDocument) lastDocumentRef.current = { style: coverStyle, document: answeredDocument };
  const previous = lastDocumentRef.current;
  const activeDocument =
    answeredDocument ?? (previous && previous.style !== coverStyle ? previous.document : null);
  const coverDocumentAnswered =
    !coverSource ||
    !coverStyleDocument ||
    (document !== null && document.key === styleKey);
  // Latched: the map waits for the FIRST answer and then stays. A style change
  // asks the proxy again and would otherwise read as "not ready" for the
  // round trip, and a map torn down for that takes the deck overlay, its
  // layers and the camera with it.
  const readyRef = useRef(false);
  readyRef.current ||= cover.answered && terrain.answered && coverDocumentAnswered;
  const ready = readyRef.current;
  // Configured, reachable, and not a style document. Knowable during render
  // from the configuration alone, so it is derived rather than pushed into
  // state by an effect -- and it is named rather than reported as "no
  // basemap", because the deployment HAS one and an operator sent to configure
  // a basemap would find one already there with nothing to change.
  const templateFault =
    coverSource && !coverStyleDocument ? TILE_TEMPLATE_FAULT : null;
  const styleFault =
    templateFault ?? (document?.key === styleKey ? document.fault : null);

  // --- terrain -------------------------------------------------------------
  // A terrain source with no declared encoding is refused SERVER-side, so a
  // usable token always arrives with one. Read defensively anyway: a client
  // that guessed a decoder for an unrecognised declaration would render a
  // plausible, wrong landscape rather than fail, which is the one outcome this
  // whole path exists to make impossible.
  const terrainEncoding = terrain.config?.encoding ?? null;
  const terrainSource = terrainEncoding ? terrain.source : null;

  const demSource = useMemo<GeoStyleSource | null>(
    () =>
      terrainSource && terrainEncoding
        ? geoTerrainSource({
            projectId,
            style: TERRAIN_BASEMAP_STYLE,
            source: terrainSource,
            encoding: terrainEncoding,
            maxZoom: terrainMaxZoom ?? 0,
            tileSize: terrainTileSize ?? 256,
          })
        : null,
    // Keyed on SCALARS, never on the config object: a memo that depended on
    // the freshly allocated config would hand MapLibre a new source object on
    // every render, and a changed source identity is a style reload.
    [
      projectId,
      terrainEncoding,
      terrainMaxZoom,
      terrainSource,
      terrainTileSize,
    ],
  );

  // The style MapLibre actually gets. Rebuilt only when the document, the
  // elevation source or the theme changes -- never per render, because a new
  // style identity makes the map reload every tile it is holding.
  // Memoized on the theme alone, so the seconds before the proxy answers and
  // the whole life of an unconfigured pane run on ONE style identity. A fresh
  // blank style per render would make the sync effect reload the map on every
  // frame.
  const blank = useMemo(() => blankGeoStyle(theme), [theme]);
  // A style that extrudes is drawn AS PUBLISHED; a style that does not gets our
  // extrusion. Both halves are load-bearing and neither is a special case for
  // a named style -- see ``withGeoBuildings``.
  // Place-name styling is applied here rather than at fetch time so a change
  // of preference restyles the document the pane already holds.
  const style = useMemo(
    () =>
      activeDocument
        ? prepareGeoStyle({
            style: withGeoBuildings(
              styleBasemapLabels(themedDocument(activeDocument, basemapStyle), { labels: placeLabels, size: placeLabelSize }),
              theme,
            ),
            terrain: demSource,
          })
        : blank,
    [activeDocument, basemapStyle, blank, demSource, placeLabels, placeLabelSize, theme],
  );

  const requestPrefix = useMemo(
    () => basemapProjectPrefix(projectId),
    [projectId],
  );

  // Which style a failed request belonged to, decided by its URL. The two
  // styles have separate source tokens and separate deployment variables, so
  // reporting a terrain 409 against the ground cover would tell an operator to
  // configure a style that is already configured.
  const terrainRequestPrefix =
    terrainSource &&
    basemapStylePrefix(projectId, TERRAIN_BASEMAP_STYLE, terrainSource);
  const onRequestFailed = useCallback(
    (status: number, url: string) => {
      const target =
        terrainRequestPrefix && url.startsWith(terrainRequestPrefix)
          ? terrain
          : cover;
      if (status === BASEMAP_SOURCE_CHANGED_STATUS) {
        // The source changed while this pane was open. Reloading the
        // configuration produces a new token, so every URL changes and the
        // week of cached bytes under the old one is orphaned rather than mixed
        // into the new map a tile at a time.
        target.onSourceChanged();
        return;
      }
      const reason = basemapUnavailableReason(status);
      if (reason) target.onUnavailable(reason);
    },
    [cover, terrain, terrainRequestPrefix],
  );

  // No basemap is a supported deployment, not a broken one. A graticule keeps
  // the scene readable as a map rather than dots in a void, and it is the one
  // layer that legitimately depends on the camera: its lines are generated for
  // the visible box. Nothing else in the scene rebuilds with it.
  const groundAbsent = Boolean(cover.reason) || Boolean(styleFault);
  const graticule = useMemo(
    () =>
      groundAbsent
        ? (createGraticuleLayer(
            graticuleLines(
              viewportBounds(viewState, size),
              viewState.zoom,
              theme,
            ),
          ) as unknown as Layer)
        : null,
    [groundAbsent, theme, viewState, size],
  );

  return {
    ready,
    style,
    requestPrefix,
    onRequestFailed,
    graticule,
    unavailable: cover.reason,
    unavailableDetail: cover.detail,
    styleFault,
    // A terrain source that IS configured and drawing has no notice. One that
    // is configured but refused, or not configured at all, has exactly one --
    // and the pane states it rather than leaving an operator to wonder whether
    // the ground is flat because the world is.
    //
    // Silent until the proxy has ANSWERED, or every pane would flash the
    // notice for the length of one request.
    terrainUnavailable:
      demSource || !terrain.answered
        ? null
        : (terrain.reason ?? "not_configured"),
    terrainUnavailableDetail:
      demSource || !terrain.answered ? null : terrain.detail,
  };
}
