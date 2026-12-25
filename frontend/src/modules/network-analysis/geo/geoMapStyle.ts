/**
 * The MapLibre style document the geographic pane draws its ground from.
 *
 * The pane used to hand-roll its basemap: a palette of fills per vector layer
 * class, applied by this client to raw MVT features. That is gone. A published
 * cartographic style is the work of people who do this for a living, and the
 * hand-rolled one was unreadable next to it, so the pane now loads a real style
 * document (OpenFreeMap's, served through our proxy) and lets MapLibre draw it.
 *
 * THE PROXY INVARIANT IS UNCHANGED AND IS THE REASON THIS MODULE EXISTS.
 * The browser never contacts a tile host: a tile request traces the viewport,
 * and the viewport of an analysis is the question being asked. A style document
 * makes that harder than tiles alone did, because a style carries FOUR classes
 * of URL -- tiles, TileJSON refs, glyph ranges and sprite sheets -- and every
 * one of them is a request the browser will make on its own. The server
 * rewrites all four to address the proxy (see the style route in
 * ``backend/api/network/basemap.py``).
 *
 * SO THIS MODULE AUDITS WHAT THE SERVER SENT. ``styleOffOriginUrls`` walks the
 * document and returns every URL that does NOT address this style's own proxy
 * prefix, and the pane refuses to load a style that has any. That is not
 * defence in depth for its own sake: a rewriter that misses one source -- a
 * sprite, a second vector source a style added in an upstream release -- fails
 * SILENTLY and beautifully, because the map still draws. The only symptom is
 * the browser talking to a CDN, which is the exact disclosure the proxy exists
 * to prevent, and nobody would see it in a screenshot.
 *
 * The terrain source is injected HERE rather than being expected from upstream,
 * because elevation is our own separately configured style: the published
 * cartographic style knows nothing about it.
 */

import { BASE_URL, apiFetch } from "@/api/client";
import type { BasemapTileEncoding } from "./geoBasemap";
import { basemapTileUrlTemplate } from "./geoBasemap";
import {
  basemapProjectPrefix,
  basemapStylePrefix,
  documentOrigin,
} from "./geoMapOrigin";
import { defineSourceText } from "@/lib/i18n";


export { basemapProjectPrefix, basemapStylePrefix, documentOrigin };

/**
 * The parts of a MapLibre style this module reads.
 *
 * Structural rather than imported from the style spec package, for the reason
 * the 3D tiles module types its picked tile structurally: the only fields this
 * code may depend on are the ones it actually touches, and a structural type
 * says exactly that. It also keeps this module -- which is pure, and tested
 * without a GL context -- free of a MapLibre import.
 */
export interface GeoStyleSource {
  type?: string;
  /** A TileJSON reference. Rewritten to the proxy's own tilejson route rather
   *  than inlined, so MapLibre resolves it natively and the two documents keep
   *  separate cache entries. */
  url?: string;
  tiles?: string[];
  /** The image and video source forms. */
  urls?: string[];
  attribution?: string;
  [key: string]: unknown;
}

export interface GeoStyleLayer {
  id: string;
  type: string;
  source?: string;
  "source-layer"?: string;
  layout?: Record<string, unknown>;
  paint?: Record<string, unknown>;
  [key: string]: unknown;
}

export interface GeoStyleDocument {
  version: number;
  sources: Record<string, GeoStyleSource>;
  layers: GeoStyleLayer[];
  glyphs?: string;
  sprite?: string | Array<{ id: string; url: string }>;
  terrain?: { source: string; exaggeration?: number };
  [key: string]: unknown;
}

/**
 * The style document's own address on the proxy.
 *
 * ``remainder`` is the path the configuration answered with -- the style's own
 * path on its host, which is not derivable here: a hosted style may be
 * ``/styles/liberty`` with no extension at all. It is encoded per SEGMENT
 * rather than whole: the value came from the server, but it is being pasted
 * into a URL here, and a segment carrying a ``?`` or a ``#`` would silently
 * turn the rest of the path into a query or a fragment the proxy never sees.
 */
export function styleDocumentUrl(
  projectId: string,
  style: string,
  source: string,
  remainder: string,
): string {
  const encoded = remainder
    .split("/")
    .map((segment) => encodeURIComponent(segment))
    .join("/");
  return `${basemapStylePrefix(projectId, style, source)}/style/${encoded}`;
}

/**
 * Every FETCH-BEARING URL in the document that does not address this style's
 * proxy prefix.
 *
 * Empty is the only acceptable answer. See the module docstring for why a
 * partial rewrite is worse than a broken one.
 *
 * WHAT IS INSPECTED IS A CLOSED LIST, AND WIDENING IT WOULD BREAK EVERY REAL
 * STYLE. These are the fields the map issues requests from, and they are the
 * only fields the server rewrites:
 *
 *     sources[*].url        a TileJSON reference
 *     sources[*].tiles[]    tile templates
 *     sources[*].urls[]     the image and video source forms
 *     glyphs                font ranges
 *     sprite                the icon sheet, string or array form
 *
 * EVERYTHING ELSE IN THE DOCUMENT MAY CARRY A URL AND MUST BE LEFT ALONE. The
 * one that matters is ``attribution``, which carries real links -- Liberty's
 * says ``<a href="https://www.openstreetmap.org/copyright">OpenStreetMap
 * contributors</a>`` -- because that link IS the credit the tiles are licensed
 * under and the server preserves it verbatim on purpose. A person clicks it; no
 * request is issued by having it in the document.
 *
 * So a check that walked every string, or regexed the serialised document for
 * ``https?://``, would refuse every real published style on first load and name
 * openstreetmap.org as the offender. That reads exactly like a rewriter bug on
 * the server, is not one, and would send whoever debugs it into the wrong
 * codebase. The test suite pins this.
 */
export function styleOffOriginUrls(
  style: GeoStyleDocument,
  prefix: string,
): string[] {
  const offending: string[] = [];
  mapGeoStyleUrls(style, (url) => {
    // ``data:`` is bytes already in hand, not a request. Styles use it for
    // inline images, and calling it an off-origin URL would refuse a document
    // that leaks nothing.
    if (!url.startsWith("data:") && !url.startsWith(prefix)) {
      offending.push(url);
    }
    return url;
  });
  return offending;
}

/**
 * The one traversal of the fetch-bearing fields, shared by every pass over
 * them.
 *
 * SHARED BECAUSE THE TWO PASSES DIVERGING IS A LIVE FAILURE MODE, not a
 * tidiness argument. The audit and the absolutizer were written separately and
 * walked separately, and the absolutizer was missing ``sources[*].urls`` -- so
 * a video source would have been audited and then left in the relative form
 * MapLibre refuses at parse time. That is the same shape as the sprite defect
 * that made the map render nothing: one field in the wrong spelling, refused
 * before any guard could see it, reported as nothing at all.
 *
 * ``fn`` returns the replacement for each URL, so a read-only pass returns its
 * argument unchanged and discards the result. Non-string and empty slots are
 * never visited, so neither caller has to restate that check.
 */
export function mapGeoStyleUrls(
  style: GeoStyleDocument,
  fn: (url: string) => string,
): GeoStyleDocument {
  const at = (url: unknown): string | undefined =>
    typeof url === "string" && url !== "" ? fn(url) : undefined;
  const keep = <T>(next: T | undefined, previous: T): T =>
    next === undefined ? previous : next;

  const sources: GeoStyleDocument["sources"] = {};
  for (const [name, source] of Object.entries(style.sources ?? {})) {
    sources[name] = {
      ...source,
      ...(source?.url ? { url: keep(at(source.url), source.url) } : {}),
      ...(source?.tiles
        ? { tiles: source.tiles.map((t) => keep(at(t), t)) }
        : {}),
      // The image and video source forms carry an ARRAY under a different key.
      // Rare in a basemap style and trivial to miss, which is exactly why it is
      // handled here once: a source class nobody thought about is a source
      // class nobody rewrote either.
      ...(source?.urls ? { urls: source.urls.map((u) => keep(at(u), u)) } : {}),
    };
  }

  return {
    ...style,
    sources,
    ...(style.glyphs ? { glyphs: keep(at(style.glyphs), style.glyphs) } : {}),
    ...(style.sprite
      ? {
          sprite: Array.isArray(style.sprite)
            ? style.sprite.map((entry) => ({
                ...entry,
                url: keep(at(entry?.url), entry.url),
              }))
            : keep(at(style.sprite), style.sprite),
        }
      : {}),
  };
}

/**
 * The same document with every proxy URL resolved against this origin.
 *
 * The server answers with ROOT-RELATIVE URLs on purpose: it does not know the
 * origin a browser reached it on, and guessing one from forwarded headers is a
 * way to serve a document that names the wrong host. The client has no such
 * problem -- it knows its origin exactly -- so absolutizing belongs here.
 *
 * It is not optional. MapLibre REFUSES a relative sprite outright ("Invalid
 * sprite URL ..., must be absolute"), which surfaces as a style error and a map
 * with no sprite-driven symbology at all: no shields, no icons, no fill
 * patterns. Tiles and glyphs happen to tolerate the relative form, but leaving
 * them in it would mean two URL shapes in one document and a request guard that
 * has to accept both -- which is how such a guard ends up accepting more than
 * it should. One shape, everywhere.
 *
 * Applied AFTER ``styleOffOriginUrls`` has passed, never before: the audit's
 * whole job is to prove the SERVER rewrote every URL, and rewriting them here
 * first would launder an unrewritten one into something that looks local.
 */
export function absolutizeGeoStyle(style: GeoStyleDocument): GeoStyleDocument {
  const origin = documentOrigin();
  // Concatenation, NOT ``new URL(url, origin).toString()``. The URL parser
  // percent-encodes curly braces, and every one of these strings is a TEMPLATE:
  // ``{z}/{x}/{y}`` for tiles, ``{fontstack}/{range}`` for glyphs. Normalizing
  // them yields ``%7Bz%7D``, which MapLibre substitutes nothing into and then
  // requests literally -- a valid-looking absolute URL that addresses no tile
  // that has ever existed.
  //
  // Concatenation is exact BECAUSE of the audit: it has already established
  // that every URL here begins with the proxy's root-relative prefix, so there
  // is no relative path to resolve and nothing to normalize away.
  return mapGeoStyleUrls(style, (url) =>
    origin && url.startsWith("/") ? `${origin}${url}` : url,
  );
}

/** Ask the proxy for the style document. Failures are the caller's to report
 *  the same way a refused tile is: the pane has a graticule for exactly this. */
export async function fetchGeoStyleDocument(
  projectId: string,
  style: string,
  source: string,
  remainder: string,
  options: { signal?: AbortSignal } = {},
): Promise<GeoStyleDocument> {
  const path = styleDocumentUrl(projectId, style, source, remainder).slice(
    BASE_URL.length,
  );
  const body = await apiFetch<GeoStyleDocument>(path, {
    signal: options.signal,
  });
  if (!body || typeof body !== "object" || !Array.isArray(body.layers)) {
    throw new Error(defineSourceText("basemap style document is not a style"));
  }
  return style === "dark" ? neutralizeDarkBasemap(body) : body;
}

export type AuditedGeoStyle =
  | { document: GeoStyleDocument; fault: null }
  | { document: null; fault: string };

/**
 * Fetch a style document through the proxy and refuse it unless every URL in
 * it addresses this project's proxy prefix; the accepted document comes back
 * absolutized. This is the off-origin gate: the pane and the style thumbnails
 * both load through it, so a style one would refuse the other cannot draw.
 * The fault names the first offending URL, so whoever reads it is sent to the
 * source or asset class the rewriter missed rather than to the whole document.
 */
export async function loadAuditedGeoStyle(
  projectId: string,
  style: string,
  source: string,
  remainder: string,
  options: { signal?: AbortSignal } = {},
): Promise<AuditedGeoStyle> {
  const document = await fetchGeoStyleDocument(projectId, style, source, remainder, options);
  const offOrigin = styleOffOriginUrls(document, basemapStylePrefix(projectId, style, source));
  if (offOrigin.length > 0) {
    return {
      document: null,
      fault: `The basemap style was refused: ${offOrigin.length} URL(s) do not address this project's proxy, starting with ${offOrigin[0]}.`,
    };
  }
  // Absolutized only now, on the far side of the audit. The audit proves the
  // SERVER rewrote every URL onto the proxy; doing this first would turn an
  // unrewritten URL into one that no longer looks foreign.
  return { document: absolutizeGeoStyle(document), fault: null };
}

/** How the published style's place names are drawn on this pane. */
export type GeoPlaceLabels = "hidden" | "quiet" | "normal";
export type GeoPlaceLabelSize = "small" | "normal" | "large";
export interface GeoPlaceLabelStyle {
  labels: GeoPlaceLabels;
  size: GeoPlaceLabelSize;
}
export const DEFAULT_PLACE_LABEL_STYLE: GeoPlaceLabelStyle = {
  labels: "quiet",
  size: "normal",
};
export const GEO_PLACE_LABEL_OPTIONS: readonly GeoPlaceLabels[] = ["hidden", "quiet", "normal"];
export const GEO_PLACE_LABEL_SIZES: readonly GeoPlaceLabelSize[] = ["small", "normal", "large"];

/** Quiet place names sit behind the data: this much of full ink. */
export const BASEMAP_LABEL_OPACITY = 0.55;
/** Quiet country and state names are context, not content; shrink them this much. */
export const ADMIN_LABEL_SIZE_FACTOR = 0.8;
const LABEL_SIZE_FACTOR: Record<GeoPlaceLabelSize, number> = {
  small: 0.8,
  normal: 1,
  large: 1.3,
};

export function parseGeoPlaceLabels(value: unknown): GeoPlaceLabels | null {
  return value === "hidden" || value === "quiet" || value === "normal" ? value : null;
}
export function parseGeoPlaceLabelSize(value: unknown): GeoPlaceLabelSize | null {
  return value === "small" || value === "normal" || value === "large" ? value : null;
}

/** Country and state names, whatever a style calls them: OpenFreeMap's
 *  Liberty, Bright and Positron say ``label_country_1``/``label_state``,
 *  its Dark and Fiord say ``place_country``/``place_state``. */
const isAdminLabel = (layerId: string): boolean => /country|state|province/i.test(layerId);

/**
 * Multiply a text-size, keeping the expression the style spec accepts.
 *
 * A zoom curve cannot be wrapped in arithmetic: ``["zoom"]`` is only legal as
 * the input of a top-level ``interpolate`` or ``step``, and MapLibre refuses
 * the whole style otherwise. So the curve is kept and its OUTPUT stops are
 * scaled. ``interpolate`` is ``[op, curve, input, in, out, in, out, ...]`` and
 * ``step`` is ``[op, input, out, in, out, ...]``; every other shape the
 * published styles do not use is returned unchanged.
 */
function scaleTextSize(value: unknown, factor: number): unknown {
  if (typeof value === "number") return value * factor;
  if (!Array.isArray(value)) return value;
  const [op] = value;
  const firstOutput = op === "interpolate" ? 4 : op === "step" ? 2 : -1;
  if (firstOutput < 0) return value;
  return value.map((entry, index) =>
    index >= firstOutput &&
    (index - firstOutput) % 2 === 0 &&
    typeof entry === "number"
      ? entry * factor
      : entry,
  );
}

/** A symbol layer that draws text: place names, street names, water names,
 *  points of interest, road shields. One-way arrows are icons only. */
function isTextLayer(layer: GeoStyleLayer): boolean {
  return layer.type === "symbol" && layer.layout?.["text-field"] !== undefined;
}

/** The font stack the style's own labels use. A symbol layer this pane adds
 *  must name a face the style's glyph endpoint serves, or MapLibre draws
 *  nothing; the style's first text layer is the one face known to exist. */
export function basemapTextFont(layers: GeoStyleLayer[]): unknown {
  return layers.find(isTextLayer)?.layout?.["text-font"] ?? ["Noto Sans Regular"];
}

/**
 * Draw the published style's labels the way this pane was asked to.
 *
 * A cartographic style labels for a map whose subject IS the geography, so its
 * names are set to be read first. On an analytical pane the subject is the
 * entities, and a screen of bold names over a hundred dots reads as a map of
 * names. ``quiet`` (the default) keeps every text layer -- place names at
 * any level, street and water names, points of interest, shields -- at about
 * half its ink with at most a thin halo and shrinks country and state names;
 * ``normal`` draws them as published; ``hidden`` drops them all. The size
 * applies to every label in any of the three. Icon-only symbols (one-way
 * arrows) are left alone.
 */
export function styleBasemapLabels(
  style: GeoStyleDocument,
  { labels, size }: GeoPlaceLabelStyle,
): GeoStyleDocument {
  return {
    ...style,
    layers: style.layers.map((layer) => {
      if (!isTextLayer(layer)) return layer;
      if (labels === "hidden") {
        return { ...layer, layout: { ...layer.layout, visibility: "none" } };
      }
      const paint: Record<string, unknown> = { ...layer.paint };
      if (labels === "quiet") {
        paint["text-opacity"] = BASEMAP_LABEL_OPACITY;
        const halo = paint["text-halo-width"];
        if (typeof halo === "number") paint["text-halo-width"] = Math.min(halo, 0.5);
      }
      const factor =
        LABEL_SIZE_FACTOR[size] *
        (labels === "quiet" && isAdminLabel(layer.id) ? ADMIN_LABEL_SIZE_FACTOR : 1);
      if (factor === 1 || layer.layout?.["text-size"] === undefined) {
        return { ...layer, paint };
      }
      const layout = {
        ...layer.layout,
        "text-size": scaleTextSize(layer.layout["text-size"], factor),
      };
      return { ...layer, paint, layout };
    }),
  };
}

/**
 * The dark deployment currently points at Liberty's light landuse palette.
 * Recolour the published vector style before MapLibre sees it instead of
 * filtering the final canvas: the analytical overlay is deliberately separate
 * from MapLibre, and a canvas filter would turn red action markers grey too.
 *
 * Keyed on Lodge's own ``dark`` style name, not on the app theme: a published
 * dark cartography an operator picks by name (Fiord, OpenFreeMap's Dark) is
 * drawn as published, so the map style dialog shows two different darks and
 * that is the truth of them.
 */
export function neutralizeDarkBasemap(
  style: GeoStyleDocument,
): GeoStyleDocument {
  const colorFor = (layerId: string, property: string): string => {
    const layer = layerId.toLowerCase();
    const key = property.toLowerCase();
    // A halo the colour of its text is a bolder text, which is how the dark
    // map's labels came to look like a heavy display face.
    if (key.includes("halo") || key.includes("background")) return "#2b3036";
    if (key.includes("text") || key.includes("icon")) return "#d4d8dc";
    if (layer.includes("water")) return "#4b535c";
    if (
      layer.includes("park") ||
      layer.includes("wood") ||
      layer.includes("grass")
    ) {
      return "#4e5550";
    }
    if (layer.includes("road") || layer.includes("transport")) return "#777e86";
    return key.includes("outline") ? "#626a73" : "#565d65";
  };
  const isColor = (value: string): boolean =>
    value === "transparent" || /^(#|rgb|hsl|rgba|hsla)/i.test(value);
  const recolor = (
    value: unknown,
    layerId: string,
    property: string,
  ): unknown => {
    if (typeof value === "string")
      return isColor(value) ? colorFor(layerId, property) : value;
    if (Array.isArray(value))
      return value.map((entry) => recolor(entry, layerId, property));
    if (value && typeof value === "object") {
      return Object.fromEntries(
        Object.entries(value).map(([key, entry]) => [
          key,
          recolor(entry, layerId, property),
        ]),
      );
    }
    return value;
  };
  return {
    ...style,
    layers: style.layers.map((layer) => {
      const paint = layer.paint;
      if (!paint) return { ...layer };
      return {
        ...layer,
        paint: Object.fromEntries(
          Object.entries(paint).map(
            ([property, value]) => [
              property,
              property.includes("color")
                ? recolor(value, layer.id, property)
                : value,
            ],
          ),
        ),
      };
    }),
  };
}

// ---------------------------------------------------------------------------
// Terrain
// ---------------------------------------------------------------------------

/** The id the injected elevation source is added under. Prefixed so it cannot
 *  collide with a source the published style already defines. */
export const GEO_TERRAIN_SOURCE_ID = "lodge-terrain-dem";

/**
 * How MapLibre names the two elevation packings we serve.
 *
 * DECLARED by the operator who configured the source, never sniffed. Terrain-RGB
 * and Terrarium are both 8-bit RGB PNGs with nothing in the bytes to tell them
 * apart, and decoding one as the other does not fail -- it renders a different
 * planet, smoothly and plausibly, with nothing about it looking wrong. That is
 * the whole reason the encoding is a deployment declaration.
 */
export function maplibreDemEncoding(
  encoding: BasemapTileEncoding,
): "terrarium" | "mapbox" {
  return encoding === "terrarium" ? "terrarium" : "mapbox";
}

export interface GeoTerrainSourceOptions {
  projectId: string;
  /** The elevation style's own id and source token, from ``/config``. A token
   *  from any other style would address a different pyramid. */
  style: string;
  source: string;
  encoding: BasemapTileEncoding;
  /** The source's declared shape. Elevation sets routinely stop several levels
   *  short of the proxy's ceiling, and asking past it spends the shared
   *  per-project rate budget on tiles that 404. */
  maxZoom: number;
  tileSize: number;
}

/**
 * Exaggeration, deliberately 1.
 *
 * The pane draws facilities on this ground and measures distances across it. A
 * vertical stretch makes relief easier to see and makes every slope a lie, and
 * an analyst reading "why is this route longer than it looks" off an
 * exaggerated hillside is reading a number the data does not support.
 */
export const GEO_TERRAIN_EXAGGERATION = 1;

export function geoTerrainSource({
  projectId,
  style,
  source,
  encoding,
  maxZoom,
  tileSize,
}: GeoTerrainSourceOptions): GeoStyleSource {
  return {
    type: "raster-dem",
    tiles: [basemapTileUrlTemplate(projectId, style, source, "png")],
    encoding: maplibreDemEncoding(encoding),
    tileSize,
    maxzoom: maxZoom,
    minzoom: 0,
  };
}

// ---------------------------------------------------------------------------
// Assembly
// ---------------------------------------------------------------------------

/**
 * The surface under a pane with NO ground configured, per theme.
 *
 * Matched to each theme's own background, so the graticule reads as a grid on
 * the pane rather than as a grid on a differently coloured rectangle inside it.
 */
const BLANK_STYLE_BACKGROUND: Record<"light" | "dark", string> = {
  dark: "#151b28",
  light: "#f0f1f5",
};

/**
 * A style with no data in it at all.
 *
 * MapLibre has no "no style" state, and the pane needs the map to EXIST even
 * when the deployment configures no basemap: the camera, the graticule and
 * every mark the graph draws all live inside it now. Without this the
 * unconfigured case -- which is the default case -- would have no map, no
 * overlay and therefore no dots, instead of the honest grid it is supposed to
 * have.
 *
 * It is also what the map is constructed with for the fraction of a second
 * before the proxy answers, which is why it paints a background rather than
 * nothing: a transparent canvas over the pane's own surface flashes.
 */
export function blankGeoStyle(theme: "light" | "dark"): GeoStyleDocument {
  return {
    version: 8,
    sources: {},
    layers: [
      {
        id: "lodge-blank-background",
        type: "background",
        paint: { "background-color": BLANK_STYLE_BACKGROUND[theme] },
      },
    ],
  };
}

export interface PrepareGeoStyleOptions {
  style: GeoStyleDocument;
  /** The elevation source to drape the ground on, or null when the deployment
   *  configures none. Null means flat ground and a notice, never a synthesised
   *  surface: an invented landscape under real facilities is a claim about the
   *  world that no data supports. */
  terrain: GeoStyleSource | null;
}

/**
 * The style the map is actually given: the published document as authored,
 * plus our own elevation source.
 *
 * Copies rather than mutates. The fetched document is held in React state and
 * handed to MapLibre, which keeps its own references into it; mutating it in
 * place would make a second call to this function operate on an already-
 * modified style and would make the memo that produced it lie about its input.
 */
export function prepareGeoStyle({
  style,
  terrain,
}: PrepareGeoStyleOptions): GeoStyleDocument {
  const sources = { ...style.sources };
  const next: GeoStyleDocument = {
    ...style,
    sources,
    layers: [...style.layers],
  };
  if (terrain) {
    sources[GEO_TERRAIN_SOURCE_ID] = terrain;
    next.terrain = {
      source: GEO_TERRAIN_SOURCE_ID,
      exaggeration: GEO_TERRAIN_EXAGGERATION,
    };
  } else {
    // Explicitly removed rather than left as whatever the upstream document
    // said. A style that shipped a terrain block pointing at a source we did
    // not inject would leave MapLibre asking for elevation from a source that
    // does not exist, which fails as a flat map with an error in the console.
    delete next.terrain;
  }
  return next;
}
