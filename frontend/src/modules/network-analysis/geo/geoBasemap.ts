import type { LocalizedText } from "@/lib/i18n";
import { defineSourceText, defineText, localizeText } from "@/lib/i18n";
/**
 * Basemap configuration, tile addressing and the fallback graticule for the
 * geographic pane. Everything is served through the Lodge API.
 *
 * The browser never talks to a tile host. A tile request traces the viewport,
 * and the viewport of an analysis is the question being asked; leaking that
 * plus the workstation address to a public CDN is exactly what this pane is
 * supposed to avoid. Everything here points at ``/network/basemap/...``, which
 * is the audited proxy, and there is deliberately no code path that accepts a
 * third-party URL: the deleted geographic workspace's ``validateBasemapUrl``
 * moved server-side into ``backend/api/network/basemap.py`` because a
 * client-side allowlist protects nothing once the request leaves the browser.
 *
 * A deployment with no tile template configured is the default and is not an
 * error: the proxy answers 409 and the pane draws a graticule instead. A map
 * with no basemap is legible; a map that silently calls out to OpenStreetMap
 * is a disclosure. The same is true one style at a time -- a deployment that
 * configures dark and not light draws the graticule under the light theme and
 * says which template is missing, rather than serving the dark tile set under
 * the light theme's name.
 *
 * The basemap is VECTOR, and it is drawn by MAPLIBRE from a published
 * cartographic style rather than by this client from a palette of its own. The
 * hand-rolled style that used to sit next door was legible and amateur, and
 * legible is not the bar for the ground under an analysis. What this module
 * still owns is everything that is about the PROXY rather than about
 * cartography: which source token a style resolved to, how a tile is addressed,
 * what to say when a style is not configured, and the grid the pane draws when
 * none is. The style document itself is fetched and audited in ``geoMapStyle``.
 *
 * ELEVATION rides the same proxy, on the ``.png`` extension, under its own
 * style, and becomes MapLibre's ``raster-dem`` source. Its packing is a
 * deployment DECLARATION and is never sniffed: Terrain-RGB and Terrarium are
 * both 8-bit RGB PNGs, so the wrong decoder renders a plausible wrong planet
 * rather than failing.
 */

import { LineLayer } from "@deck.gl/layers";
import { COORDINATE_SYSTEM } from "@deck.gl/core";
import {
  BASE_URL,
  ApiRequestError,
  apiFetch,
} from "@/api/client";
import { wrapLongitude } from "./geoCoordinates";

export const GRATICULE_LAYER_ID = "network-geo-graticule";

/** Matches the server's ``_STYLE_RE``. A style id becomes a URL path segment,
 *  so it is validated here as well as there. */
const STYLE_PATTERN = /^[a-z0-9][a-z0-9_-]{0,31}$/;

/**
 * The map follows the APP's theme.
 *
 * It is not a separate setting, because the inconsistency an operator actually
 * reacts to is a dark application around a light map. One switch decides both,
 * and every colour below is stated for both sides of it, so neither is the one
 * that was tuned and neither is the one that was inherited.
 */
export type GeoTheme = "light" | "dark";

/** Ink for a count written over the map (cluster bubbles, region fills).
 *  Read against the ramp, which runs indigo to yellow, not against the
 *  basemap: the mark under it is opaque enough to be the background. */
export const GEO_COUNT_INK: Record<
  GeoTheme,
  { ink: [number, number, number, number]; halo: [number, number, number, number] }
> = {
  dark: { ink: [255, 255, 255, 255], halo: [7, 9, 16, 200] },
  light: { ink: [15, 23, 42, 255], halo: [255, 255, 255, 200] },
};

/**
 * The two style ids the pane asks for its GROUND COVER, keyed by the theme
 * that decides between them.
 *
 * Each id names its OWN ``LODGE_BASEMAP_TILE_TEMPLATE_<STYLE>`` deployment
 * variable, and a style whose variable is unset is refused rather than served
 * from the unsuffixed one: a style id is a claim about which tile set is being
 * drawn, and the substitution served ``dark_all`` tiles to a pane asking for
 * "light". Ids only: the URL lives in deployment config, not in the bundle,
 * which is what makes an air-gapped tile set a configuration change rather than
 * a code change.
 */
export const BASEMAP_STYLE_FOR_THEME: Record<GeoTheme, string> = {
  dark: "dark",
  light: "light",
};

/** Whether ``value`` can name a ground style: the proxy's own pattern, and
 *  never the elevation style, which is a measurement rather than a picture. */
export function isBasemapStyleName(value: unknown): value is string {
  return typeof value === "string" && STYLE_PATTERN.test(value) && value !== TERRAIN_BASEMAP_STYLE;
}

/** The ground style a pane draws: the one it chose, else the theme's. */
export function basemapStyleForTheme(theme: GeoTheme, chosen: string | null): string {
  return chosen ?? BASEMAP_STYLE_FOR_THEME[theme];
}

/** Every ground style this deployment configures as cartography, by name. */
export async function fetchBasemapStyles(
  projectId: string,
  options: { signal?: AbortSignal } = {},
): Promise<string[]> {
  const body = await apiFetch<{ styles?: unknown[] }>(
    `/network/basemap/${encodeURIComponent(projectId)}/styles`,
    { signal: options.signal },
  );
  return (body?.styles ?? []).filter(isBasemapStyleName);
}

/**
 * The style whose tiles are a MEASUREMENT rather than a picture.
 *
 * One style for both themes, unlike the ground cover: elevation is a property
 * of the world, and there is no dark version of a mountain. What the theme
 * decides is how the ground drawn ON that surface is coloured, which is the
 * cartographic style's business rather than this module's.
 */
export const TERRAIN_BASEMAP_STYLE = "terrain";

// The proxy refuses z > 18 outright. Asking for more would 422 every tile.
export const MAX_BASEMAP_ZOOM = 18;

/**
 * How far in the CAMERA may travel, which is not the same number.
 *
 * ``MAX_BASEMAP_ZOOM`` is a property of the tile pyramid: past level 18 the
 * proxy refuses. The camera is not bounded by it, because MapLibre overzooms --
 * it keeps drawing the deepest tile it has, at whatever scale the camera asks
 * for -- and a vector tile overzoomed by two levels is still crisp, since the
 * geometry in it is drawn at the camera's resolution rather than resampled like
 * a raster. Two extra levels is the range where a single building's footprint
 * fills a useful part of the frame, which is the whole point of having
 * extruded them.
 */
export const GEO_MAX_ZOOM = 20;

/** Tile edge length the proxy assumes when a style declares none, matching the
 *  server's own default. */
export const DEFAULT_BASEMAP_TILE_SIZE = 256;

export type BasemapUnavailableReason =
  "not_configured" | "not_permitted" | "unreachable";

/** How a style's elevation tiles pack metres into RGB. Never inferred from the
 *  bytes: Terrain-RGB and Terrarium are both 8-bit RGB PNGs, so the wrong
 *  decoder produces a plausible landscape rather than an error. */
export type BasemapTileEncoding = "rgb" | "terrarium";

/** Matches the server's ``_SOURCE_TOKEN_RE``. Sixteen hex characters naming
 *  the RESOLVED tile template, and a path segment like the style, so it is
 *  validated on both sides. */
const SOURCE_PATTERN = /^[0-9a-f]{16}$/;

/** Which payload class a tile URL asks for. The proxy runs one pyramid and two
 *  extensions: ``pbf`` is a Mapbox Vector Tile, ``png`` is an image -- either
 *  ground imagery or an elevation raster. The extension is what decides which
 *  content types the proxy will accept from the source and which media type it
 *  returns, so it is stated at every call site rather than defaulted. */
export type BasemapTileExtension = "pbf" | "png";

/**
 * What the pane learns before it asks for a tile.
 *
 * ``source`` names the template the deployment resolved at that moment. It is
 * in every tile URL, which is what makes an operator's change of tile source
 * reach a browser: the tiles are cached for a week with no revalidation, so
 * without a token in the URL the same address addressed both the old source
 * and the new one, and the pane filled the gaps in one generation's cached
 * tiles with the other's. That is the patchwork of light and dark tiles on one
 * screen, and it is a property of the URL, not of any particular switch.
 *
 * The last three fields are the facts a tile's bytes cannot state about
 * themselves, each with a failure mode that renders successfully and is wrong.
 */
export interface BasemapConfig {
  style: string;
  source: string | null;
  reason: BasemapUnavailableReason | null;
  /** The proxy's own sentence for why, when it has one. It is the only thing
   *  that can name WHICH style or host is missing, and "no basemap is
   *  configured" would otherwise send an operator to a deployment that is
   *  configured, for a style the pane did not ask for. Null when the reason
   *  came from a tile status rather than from the configuration route. */
  detail: string | null;
  /** Declared elevation packing, or null for a style whose tiles are a
   *  picture. A terrain style with no declaration is refused server-side, so
   *  this is never null alongside a usable ``source`` for that style. */
  encoding: BasemapTileEncoding | null;
  /** The deepest level this source actually has. Never above
   *  ``MAX_BASEMAP_ZOOM``; commonly well below it for elevation sets. */
  maxZoom: number;
  /** Edge length of one tile in pixels. Decides which tile LEVEL a camera zoom
   *  asks for, so reading it wrong draws the map at the wrong scale. */
  tileSize: number;
  /** The remainder that addresses this style's MapLibre STYLE DOCUMENT through
   *  the proxy, or null for a style configured as a plain tile pyramid.
   *
   *  It is how the pane tells the two kinds of style apart, and the pane can
   *  only draw the first: MapLibre needs a document that names its own
   *  sources, glyphs and sprite. A configured tile template is reported rather
   *  than turned into a synthetic one-source style, because a style this repo
   *  invented is exactly the hand-rolled cartography that was deleted. */
  styleDocument: string | null;
}

/**
 * The same address with ``{z}/{x}/{y}`` left in place.
 *
 * deck.gl's ``MVTLayer`` and ``TerrainLayer`` take a URL TEMPLATE rather than a
 * per-tile callback, so the template is the primitive and the concrete URL
 * above is derived from it. One function builds both, which is what keeps the
 * prefetcher warming exactly the addresses the layers ask for.
 */
export function basemapTileUrlTemplate(
  projectId: string,
  style: string,
  source: string,
  extension: BasemapTileExtension,
): string {
  if (!STYLE_PATTERN.test(style)) {
    throw new Error(defineSourceText("Invalid basemap style: {value0}", { value0: style }));
  }
  if (!SOURCE_PATTERN.test(source)) {
    throw new Error(defineSourceText("Invalid basemap source token: {value0}", { value0: source }));
  }
  return `${BASE_URL}/network/basemap/${encodeURIComponent(projectId)}/${style}/${source}/{z}/{x}/{y}.${extension}`;
}

/**
 * Ask the proxy which source this pane should draw, and why it cannot.
 *
 * One request per pane per style. Everything it answers is either a token the
 * tile URLs need or a sentence the pane shows instead of a map, so a failure
 * here is reported the same way a failed tile is rather than thrown: the pane
 * has a graticule for exactly this case.
 */
export async function fetchBasemapConfig(
  projectId: string,
  style: string,
  options: { signal?: AbortSignal } = {},
): Promise<BasemapConfig> {
  let body: Partial<RawBasemapConfig> | null;
  try {
    // Through ``apiFetch``, not a bare fetch: it carries the single
    // cookie-refresh-and-retry on 401. A session that expires while a
    // geographic pane is open would otherwise resolve the configuration to
    // ``not_permitted`` and drop a working map to a graticule, on the one
    // request the pane makes before any tile.
    body = await apiFetch<Partial<RawBasemapConfig> | null>(
      `/network/basemap/${encodeURIComponent(projectId)}/${style}/config`,
      { signal: options.signal },
    );
  } catch (cause) {
    return {
      style,
      source: null,
      reason:
        cause instanceof ApiRequestError
          ? (basemapUnavailableReason(cause.status) ?? "unreachable")
          : "unreachable",
      detail: null,
      encoding: null,
      maxZoom: MAX_BASEMAP_ZOOM,
      tileSize: DEFAULT_BASEMAP_TILE_SIZE,
      styleDocument: null,
    };
  }
  const source =
    typeof body?.source === "string" && SOURCE_PATTERN.test(body.source)
      ? body.source
      : null;
  // A body with neither a usable token nor a reason is a proxy this build does
  // not understand, and the honest answer to that is the graticule.
  return {
    style,
    source,
    reason: source ? null : (body?.reason ?? "unreachable"),
    detail: source ? null : normaliseBasemapDetail(body?.detail),
    encoding: normaliseBasemapEncoding(body?.encoding),
    maxZoom: normaliseBasemapMaxZoom(body?.max_zoom),
    tileSize: normaliseBasemapTileSize(body?.tile_size),
    styleDocument:
      typeof body?.style_document === "string" && body.style_document
        ? body.style_document
        : null,
  };
}

/** The wire shape, which is snake_case. Named separately rather than folded
 *  into ``BasemapConfig`` so the camelCase the rest of the module reads is not
 *  quietly the server's spelling. */
interface RawBasemapConfig {
  style: string;
  source: string | null;
  reason: BasemapUnavailableReason | null;
  detail: string | null;
  encoding: string | null;
  max_zoom: number;
  tile_size: number;
  style_document: string | null;
}

/** Bounded on the way in. The sentence is deployment configuration rendered
 *  into a corner of the canvas, so a runaway one would push the pane's other
 *  readouts off it. */
const BASEMAP_DETAIL_MAX_CHARS = 200;

function normaliseBasemapDetail(detail: unknown): string | null {
  if (typeof detail !== "string") return null;
  const trimmed = detail.trim();
  if (!trimmed) return null;
  return trimmed.length > BASEMAP_DETAIL_MAX_CHARS
    ? `${trimmed.slice(0, BASEMAP_DETAIL_MAX_CHARS - 1)}…`
    : trimmed;
}

/**
 * The declared encoding, or null.
 *
 * A value this build does not recognise resolves to null, which the terrain
 * layer reads as "not configured" and draws nothing for. That is deliberate
 * and it is the only safe reading: the alternative is to pick a decoder, and
 * the whole reason the encoding is declared is that picking wrong renders a
 * landscape instead of an error.
 */
function normaliseBasemapEncoding(
  encoding: unknown,
): BasemapTileEncoding | null {
  return encoding === "rgb" || encoding === "terrarium" ? encoding : null;
}

function normaliseBasemapMaxZoom(maxZoom: unknown): number {
  if (typeof maxZoom !== "number" || !Number.isFinite(maxZoom)) {
    return MAX_BASEMAP_ZOOM;
  }
  return Math.min(MAX_BASEMAP_ZOOM, Math.max(0, Math.floor(maxZoom)));
}

/** Only the two sizes a slippy scheme uses. Anything else is a proxy this
 *  build does not understand, and guessing would draw the map at the wrong
 *  scale with nothing about it looking wrong. */
function normaliseBasemapTileSize(tileSize: unknown): number {
  return tileSize === 512 ? 512 : DEFAULT_BASEMAP_TILE_SIZE;
}

/** The proxy's answer for a tile URL whose source token no longer names the
 *  configured source. Deliberately its own status: it is neither a broken
 *  basemap nor a missing tile, and the pane's response to it is to reload the
 *  configuration rather than to show the operator anything. */
export const BASEMAP_SOURCE_CHANGED_STATUS = 410;

/** Map a proxy status onto the reason the pane shows the operator. ``null``
 *  means "this tile failed but the basemap itself is fine" (a 5xx blip, a 429
 *  from panning fast, or the source change above), which must not tear the
 *  basemap down. */
export function basemapUnavailableReason(
  status: number,
): BasemapUnavailableReason | null {
  if (status === 409) return "not_configured";
  if (status === 403 || status === 401) return "not_permitted";
  if (status === 404 || status === 422) return "unreachable";
  return null;
}

export const BASEMAP_UNAVAILABLE_MESSAGE: Record<
  BasemapUnavailableReason,
  LocalizedText
> = {
  not_configured:
    defineText("No basemap is configured for this style. Showing coordinates only."),
  not_permitted:
    defineText("The configured basemap host is not on this project's egress allowlist."),
  unreachable:
    defineText("The basemap tile service did not answer. Showing coordinates only."),
};

/**
 * What the pane says instead of drawing a map.
 *
 * The proxy's own sentence when it has one, because only the server knows
 * WHICH style has no template or WHICH host is missing from the allowlist, and
 * a deployment that configures dark and not light is configured -- the generic
 * sentence would send an operator looking in the wrong place. The static
 * message is the fallback for a reason that came from a tile status, which
 * carries no such sentence.
 */
export function basemapUnavailableMessage(
  reason: BasemapUnavailableReason,
  detail?: string | null,
): string {
  return detail ?? localizeText(BASEMAP_UNAVAILABLE_MESSAGE[reason]);
}

// ---------------------------------------------------------------------------
// Prefetch: REMOVED
// ---------------------------------------------------------------------------
//
// A tile prefetcher lived here. It composed
// ``{style}/{source}/{z}/{x}/{y}.{ext}`` and warmed the addresses it expected
// the map to request next.
//
// MapLibre does not request those addresses. A style document's tiles are
// served through the ``/tiles/{path}`` catch-all, which preserves the UPSTREAM
// path -- and OpenFreeMap's carries a dated version segment that appears
// nowhere except inside the TileJSON. No amount of configuration composes it.
//
// So every warmed URL 409'd: no cache entry, sixty wasted requests per pane
// open, and a shared per-project rate budget spent competing with the map doing
// the real work. Rebuilding it against the TileJSON would only duplicate the
// fetches MapLibre already schedules around the viewport, which is why this is
// a deletion and not a repair.

/** Degree step that keeps a graticule readable at a given zoom: roughly 4 to
 *  8 lines across the viewport at every scale. */
export function graticuleStepDegrees(zoom: number): number {
  const steps = [
    30, 10, 5, 2, 1, 0.5, 0.2, 0.1, 0.05, 0.02, 0.01, 0.005, 0.002,
  ];
  const index = Math.min(steps.length - 1, Math.max(0, Math.round(zoom / 1.5)));
  return steps[index];
}

/** Grid ink per theme. The graticule is what the pane draws INSTEAD of a
 *  basemap, so it has to hold the same relationship to the surface under it in
 *  both: a light steel over the dark surface, a slate over the light one, with
 *  the axes carrying more weight than the rest. */
const GRATICULE_COLORS: Record<
  GeoTheme,
  {
    line: [number, number, number, number];
    axis: [number, number, number, number];
  }
> = {
  dark: { line: [96, 116, 148, 70], axis: [120, 148, 190, 130] },
  light: { line: [100, 116, 139, 60], axis: [51, 65, 85, 120] },
};

export interface GraticuleLine {
  source: [number, number];
  target: [number, number];
  color: [number, number, number, number];
}

/**
 * Meridians and parallels covering a viewport. The equator and prime meridian
 * are drawn brighter so an operator can orient without labels.
 *
 * Longitudes are emitted unwrapped across the box so a viewport straddling the
 * antimeridian still gets a continuous grid instead of one that stops dead at
 * 180.
 */
export function graticuleLines(
  bounds: { minLon: number; minLat: number; maxLon: number; maxLat: number },
  zoom: number,
  theme: GeoTheme,
): GraticuleLine[] {
  const { line: lineColor, axis: axisColor } = GRATICULE_COLORS[theme];
  const step = graticuleStepDegrees(zoom);
  const west = bounds.minLon;
  const east =
    bounds.maxLon >= bounds.minLon ? bounds.maxLon : bounds.maxLon + 360;
  const south = Math.max(-85, Math.min(bounds.minLat, bounds.maxLat));
  const north = Math.min(85, Math.max(bounds.minLat, bounds.maxLat));
  const lines: GraticuleLine[] = [];
  const firstMeridian = Math.ceil(west / step) * step;
  for (let lon = firstMeridian; lon <= east; lon += step) {
    const wrapped = wrapLongitude(lon);
    lines.push({
      source: [wrapped, south],
      target: [wrapped, north],
      color: Math.abs(wrapped) < step / 2 ? axisColor : lineColor,
    });
  }
  const firstParallel = Math.ceil(south / step) * step;
  for (let lat = firstParallel; lat <= north; lat += step) {
    lines.push({
      source: [west, lat],
      target: [east, lat],
      color: Math.abs(lat) < step / 2 ? axisColor : lineColor,
    });
  }
  return lines;
}

export function createGraticuleLayer(lines: GraticuleLine[]) {
  return new LineLayer<GraticuleLine>({
    id: GRATICULE_LAYER_ID,
    data: lines,
    coordinateSystem: COORDINATE_SYSTEM.LNGLAT,
    getSourcePosition: (line) => line.source,
    getTargetPosition: (line) => line.target,
    getColor: (line) => line.color,
    getWidth: 1,
    widthUnits: "pixels",
    pickable: false,
  });
}
