import type { LocalizedText } from "@/lib/i18n";
import { defineSourceText, defineText, localizeText } from "@/lib/i18n";
/**
 * A customer's own 3D tile set, served through the Lodge API.
 *
 * WHAT THIS IS FOR, and what it is NOT: the city's buildings come from the
 * basemap -- the published cartographic style carries its own fill-extrusion
 * layer over the OpenStreetMap ``building`` source -- and nothing in this
 * module is involved in drawing them.
 * This path exists for geometry a deployment HOSTS ITSELF: a CAD or BIM export
 * of a plant, a survey of a site, a model of a facility that no public basemap
 * has and that must never leave the customer's infrastructure. There is no
 * external provider behind it and there is deliberately no default set.
 *
 * It is drawn as real geometry sharing MapLibre's depth buffer, so a model
 * occludes and is occluded correctly by the terrain and the buildings around
 * it. The pane's MARKS deliberately do not (see ``geoDepth``).
 *
 * ATTRIBUTION: whatever the set declares about itself and nothing more. A
 * self-hosted model belongs to the deployment, so there is no credit this
 * client can know to require, and inventing one would assert a provenance that
 * is not true. The BASEMAP's mandatory credits are a different matter and live
 * in ``geoMapAttribution``.
 *
 * The browser never talks to a tile host. Everything here points at
 * ``/network/tiles3d/...``, which is the audited proxy, and there is
 * deliberately no code path that accepts a third-party URL: the tileset the
 * proxy returns has already had every child URI rewritten to address the proxy
 * itself, so the loader can walk the whole tree without a single request
 * leaving this origin. See ``backend/api/network/tiles3d.py`` for why each
 * server-side guard exists.
 *
 * A deployment with no 3D set configured is the default and is not an error:
 * the proxy answers 409, no layer is built, and the pane states it. That is the
 * same stance the basemap takes to a missing tile template -- a legitimate
 * deployment state, said out loud, rather than an error an operator cannot act
 * on or a silent absence they cannot explain.
 *
 * TWO THINGS WERE VERIFIED AGAINST THE INSTALLED LIBRARIES RATHER THAN ASSUMED,
 * because the design depends on both and both are easy to get wrong:
 *
 * 1. CREDENTIALS REACH EVERY CHILD REQUEST, NOT ONLY THE ROOT.
 *    ``Tile3DLayer._loadTileset`` passes its ``loadOptions`` into the
 *    ``Tileset3D`` constructor, ``Tile3D.loadContent`` spreads
 *    ``this.tileset.loadOptions`` into the ``load()`` of every tile's content,
 *    and ``@loaders.gl/core``'s ``getFetchFunction`` turns a ``fetch`` OBJECT
 *    into ``(url) => fetchFile(url, thatObject)``. So one
 *    ``loadOptions: {fetch: {credentials, headers}}`` covers the root tileset,
 *    every nested tileset and every b3dm. That is what makes "no signed URLs"
 *    a real position rather than a hope: had it covered only the root, the
 *    child requests would have arrived unauthenticated and the proxy would
 *    have had to mint signed URLs instead.
 *
 * 2. PER-FEATURE PICKING FOR b3dm IS NOT AVAILABLE, SO THE LINKING IS
 *    PER TILE. ``Tile3DLayer._getSubLayer`` routes a b3dm to
 *    ``_make3DModelLayer``, which builds a ``ScenegraphLayer`` with
 *    ``data: instances || SINGLE_DATA`` where ``SINGLE_DATA`` is the literal
 *    ``[0]``. A non-instanced b3dm is therefore ONE data record: a pick can
 *    only ever return index 0, whatever the batch table holds. On top of that
 *    ``Tile3DLayer.getPickingInfo`` overwrites ``info.object`` with the tile
 *    header, so even a sublayer that did resolve a feature would have its
 *    object discarded. Per-feature ids exist only on the ``MESH`` path
 *    (``MeshLayer.featureIds``), which is I3S, not b3dm.
 *
 *    The honest consequence is written into the pipeline rather than papered
 *    over in the UI: a pick yields the TILE, this module reads that tile's
 *    batch table, and a key is returned ONLY when the tile carries exactly one
 *    distinct value for the declared property -- which is what the conversion
 *    step guarantees by emitting one feature per tile for entity-linked sets. A
 *    tile holding several distinct keys resolves to nothing and says why,
 *    because selecting the first of them would put the operator on a different
 *    building from the one they clicked, and a linking that silently selects
 *    the wrong facility is worse than one that admits it cannot.
 */

import { Tile3DLayer } from "@deck.gl/geo-layers";
import { Tiles3DLoader } from "@loaders.gl/3d-tiles";
import {
  BASE_URL,
  ApiRequestError,
  apiEnvironmentHeaders,
  apiFetch,
} from "@/api/client";
import { GEO_SOLID_PARAMETERS } from "./geoDepth";

export const TILES3D_LAYER_ID = "network-geo-tiles3d";

/** Matches the server's ``_SET_RE``. A set id becomes a URL path segment, so
 *  it is validated here as well as there. */
const SET_PATTERN = /^[a-z0-9][a-z0-9_-]{0,31}$/;
/** Matches the server's ``_SOURCE_TOKEN_RE``. */
const SOURCE_PATTERN = /^[0-9a-f]{16}$/;

/**
 * The 3D set the pane asks for.
 *
 * One id, not a per-theme pair like the basemap's: buildings are geometry, and
 * geometry does not have a light and a dark edition. Where the theme can reach
 * them at all it does so through the mesh colour below.
 */
export const DEFAULT_TILES3D_SET = "buildings";

export type Tiles3DUnavailableReason =
  "not_configured" | "not_permitted" | "unreachable";

/** How a batch-table value becomes a Lodge entity. Mirrors the server's
 *  ``Tiles3DEntityKey``. */
export interface Tiles3DEntityKey {
  kind: "entity_id" | "property";
  batch_property: string;
  entity_type: string | null;
  property_name: string | null;
}

export interface Tiles3DConfig {
  set: string;
  source: string | null;
  reason: Tiles3DUnavailableReason | null;
  /** The proxy's own sentence for why, when it has one. Only the server knows
   *  WHICH variable is unset or WHICH host is missing from the allowlist. */
  detail: string | null;
  /** The root tileset's path relative to the configured directory. */
  root: string | null;
  entityKey: Tiles3DEntityKey | null;
}

export function tiles3dBaseUrl(
  projectId: string,
  set: string,
  source: string,
): string {
  if (!SET_PATTERN.test(set)) {
    throw new Error(defineSourceText("Invalid 3D tiles set: {value0}", { value0: set }));
  }
  if (!SOURCE_PATTERN.test(source)) {
    throw new Error(defineSourceText("Invalid 3D tiles source token: {value0}", { value0: source }));
  }
  return `${BASE_URL}/network/tiles3d/${encodeURIComponent(projectId)}/${set}/${source}`;
}

/**
 * The URL of the root tileset.
 *
 * The ONLY URL this module composes. Every other request the loader makes
 * comes from a URI the server already rewrote, which is what keeps the client
 * from having any opinion about where a tile lives.
 */
export function tiles3dRootUrl(
  projectId: string,
  set: string,
  source: string,
  root: string,
): string {
  const base = tiles3dBaseUrl(projectId, set, source);
  // Encoded per segment: the remainder came from the server, but it is being
  // pasted into a URL here and a segment containing a ``?`` or a ``#`` would
  // silently become a query or a fragment.
  const encoded = root
    .split("/")
    .map((segment) => encodeURIComponent(segment))
    .join("/");
  return `${base}/tileset/${encoded}`;
}

/** Map a proxy status onto the reason the pane shows the operator. ``null``
 *  means "this request failed but the set itself is fine" -- a 5xx blip, a 429
 *  from moving fast, or the source-changed status, none of which may tear the
 *  layer down. */
export function tiles3dUnavailableReason(
  status: number,
): Tiles3DUnavailableReason | null {
  if (status === 409) return "not_configured";
  if (status === 403 || status === 401) return "not_permitted";
  if (status === 404 || status === 422) return "unreachable";
  return null;
}

/** The proxy's answer for a URL whose source token no longer names the
 *  configured set. Its own status, because the pane's response is to reload
 *  the configuration rather than to tell the operator anything. */
export const TILES3D_SOURCE_CHANGED_STATUS = 410;

export const TILES3D_UNAVAILABLE_MESSAGE: Record<
  Tiles3DUnavailableReason,
  LocalizedText
> = {
  not_configured:
    defineText("No 3D model is configured for this project. The map still draws the basemap's own buildings."),
  not_permitted:
    defineText("The configured 3D tiles host is not on this project's egress allowlist."),
  unreachable: defineText("The 3D tiles service did not answer. Showing the flat map."),
};

export function tiles3dUnavailableMessage(
  reason: Tiles3DUnavailableReason,
  detail?: string | null,
): string {
  return detail ?? localizeText(TILES3D_UNAVAILABLE_MESSAGE[reason]);
}

const DETAIL_MAX_CHARS = 200;

function normaliseDetail(detail: unknown): string | null {
  if (typeof detail !== "string") return null;
  const trimmed = detail.trim();
  if (!trimmed) return null;
  return trimmed.length > DETAIL_MAX_CHARS
    ? `${trimmed.slice(0, DETAIL_MAX_CHARS - 1)}…`
    : trimmed;
}

function normaliseEntityKey(raw: unknown): Tiles3DEntityKey | null {
  if (!raw || typeof raw !== "object") return null;
  const value = raw as Record<string, unknown>;
  const kind = value.kind;
  const batchProperty = value.batch_property;
  if (kind !== "entity_id" && kind !== "property") return null;
  if (typeof batchProperty !== "string" || !batchProperty) return null;
  const entityType =
    typeof value.entity_type === "string" ? value.entity_type : null;
  const propertyName =
    typeof value.property_name === "string" ? value.property_name : null;
  // A property declaration missing either half cannot resolve anything, and a
  // key that cannot resolve is worse than none: the buildings would look
  // clickable and select nothing.
  if (kind === "property" && (!entityType || !propertyName)) return null;
  return {
    kind,
    batch_property: batchProperty,
    entity_type: entityType,
    property_name: propertyName,
  };
}

/**
 * Ask the proxy which 3D set this pane should draw, and why it cannot.
 *
 * One request per pane per set. A failure is reported the same way a refusal
 * is rather than thrown: the pane's answer to both is to draw no buildings and
 * say so.
 */
export async function fetchTiles3dConfig(
  projectId: string,
  set: string,
  options: { signal?: AbortSignal } = {},
): Promise<Tiles3DConfig> {
  let body: Record<string, unknown> | null;
  try {
    // Through ``apiFetch`` for the reason the basemap config uses it: it
    // carries the single cookie-refresh-and-retry on 401, and a session that
    // expires while the pane is open would otherwise resolve to
    // ``not_permitted`` and drop a working set.
    body = await apiFetch<Record<string, unknown> | null>(
      `/network/tiles3d/${encodeURIComponent(projectId)}/${set}/config`,
      { signal: options.signal },
    );
  } catch (cause) {
    return {
      set,
      source: null,
      reason:
        cause instanceof ApiRequestError
          ? (tiles3dUnavailableReason(cause.status) ?? "unreachable")
          : "unreachable",
      detail: null,
      root: null,
      entityKey: null,
    };
  }
  const source =
    typeof body?.source === "string" && SOURCE_PATTERN.test(body.source)
      ? body.source
      : null;
  const root = typeof body?.root === "string" && body.root ? body.root : null;
  // A token with no root addresses nothing, so it is not a usable answer. A
  // body with neither a usable pair nor a reason is a proxy this build does
  // not understand, and the honest answer to that is no buildings.
  const usable = source !== null && root !== null;
  return {
    set,
    source: usable ? source : null,
    root: usable ? root : null,
    reason: usable
      ? null
      : ((body?.reason as Tiles3DUnavailableReason | undefined) ??
        "unreachable"),
    detail: usable ? null : normaliseDetail(body?.detail),
    entityKey: usable ? normaliseEntityKey(body?.entity_key) : null,
  };
}

// ---------------------------------------------------------------------------
// Picking
// ---------------------------------------------------------------------------

/**
 * The shape a pick actually hands back, which is a TILE and not a feature.
 *
 * Typed structurally rather than imported from ``@loaders.gl/tiles``: the only
 * fields this module may rely on are the two it reads, and a structural type
 * says exactly that. See the module docstring for why a pick cannot carry more
 * than this for b3dm.
 */
export interface Tiles3DPickedTile {
  content?: {
    batchTableJson?: Record<string, unknown> | null;
  } | null;
}

/** What a pick resolved to, or why it did not. Every branch is reported, so a
 *  building that selects nothing can always say which case it hit. */
export type Tiles3DPickOutcome =
  | { status: "resolved"; key: string }
  | { status: "no_batch_table" }
  | { status: "key_absent" }
  | { status: "ambiguous"; distinct: number };

/**
 * The entity key a picked tile carries, under the declared batch property.
 *
 * Resolves only when the tile holds exactly ONE distinct value for that
 * property. A converted set that is entity-linked emits one feature per tile
 * precisely so this holds; a tile that batches several distinct buildings
 * cannot say which one the pointer was over, and answering with the first
 * would select a different facility from the one the operator clicked.
 */
export function tiles3dPickedKey(
  tile: Tiles3DPickedTile | null | undefined,
  batchProperty: string,
): Tiles3DPickOutcome {
  const table = tile?.content?.batchTableJson;
  if (!table || typeof table !== "object") return { status: "no_batch_table" };
  const column = (table as Record<string, unknown>)[batchProperty];
  if (!Array.isArray(column)) return { status: "key_absent" };
  const distinct = new Set<string>();
  for (const value of column) {
    if (typeof value === "string") {
      const trimmed = value.trim();
      if (trimmed) distinct.add(trimmed);
    } else if (typeof value === "number" && Number.isFinite(value)) {
      distinct.add(String(value));
    }
  }
  if (distinct.size === 0) return { status: "key_absent" };
  if (distinct.size > 1)
    return { status: "ambiguous", distinct: distinct.size };
  return { status: "resolved", key: [...distinct][0] };
}

/**
 * Turn a picked key into a Lodge entity id.
 *
 * An ``entity_id`` declaration needs no round trip -- the value IS the id, and
 * asking the server to confirm it would be a request per click for an answer
 * already in hand. A ``property`` declaration is resolved server side, because
 * the client has no index over entity properties and must not be handed one.
 */
export async function resolveTiles3dEntity(
  projectId: string,
  set: string,
  source: string,
  entityKey: Tiles3DEntityKey,
  key: string,
  options: { signal?: AbortSignal } = {},
): Promise<string | null> {
  if (entityKey.kind === "entity_id") return key;
  try {
    const body = await apiFetch<{ entity_id?: string | null } | null>(
      `/network/tiles3d/${encodeURIComponent(projectId)}/${set}/${source}/entity/${encodeURIComponent(key)}`,
      { signal: options.signal },
    );
    return typeof body?.entity_id === "string" ? body.entity_id : null;
  } catch {
    // A pick that cannot be resolved selects nothing. It is never reported as
    // a broken set: the buildings are drawing fine, and one click that found
    // no entity is a data question, not a layer failure.
    return null;
  }
}

// ---------------------------------------------------------------------------
// The layer
// ---------------------------------------------------------------------------

/**
 * Tile requests the loader keeps in flight.
 *
 * Matched to the proxy's ``TILES3D_MAX_CONCURRENT_FETCHES``. Unlike the
 * basemap's ``maxRequests`` -- which is bounded by the browser's per-origin
 * socket ceiling because warm tiles never reach the proxy's semaphore -- these
 * objects are megabytes each and largely cold, so the queue that matters is
 * the server's. Asking for more than the proxy will run concurrently only
 * moves the wait from the browser's queue into the server's, where deck.gl can
 * no longer cancel a request the camera has moved past.
 */
export const TILES3D_MAX_REQUESTS = 6;

/**
 * Megabytes of tile geometry the loader holds before evicting.
 *
 * ``Tileset3D`` defaults to 32, which is sized for a mobile device viewing a
 * mesh on its own. At 32 the loader evicts tiles that are still on screen and
 * re-fetches them on the next traversal, which under a pitched camera is
 * permanent churn: the far half of the frame is always the half being thrown
 * away.
 *
 * 512 holds a site plus the ground an operator pans across before they stop.
 * It is a ceiling the loader evicts against rather than an allocation, so a
 * small set never costs it. Fixed rather than derived from the viewport for
 * the reason the basemap's tile cache is fixed: a footprint that moves with
 * the window means the pane's memory is decided by how far an operator drags a
 * splitter.
 */
export const TILES3D_MAX_MEMORY_MB = 512;

/**
 * How much error, in screen pixels, the loader tolerates before refining.
 *
 * ``Tileset3D`` defaults to 8, which is tuned for a mesh that IS the subject.
 * Here the model is context under a network: the analysis is the dots and the
 * links, and refining structure to near-pixel accuracy spends the bandwidth
 * and the frame budget the graph on top of it needs.
 *
 * Tolerating three times the error asks for a coarser level over the same
 * ground, which cuts the tiles a frame requests several fold. It is set for
 * legibility of the GRAPH rather than of the model, and it is the single
 * biggest lever on how the pane feels over a large set. A deployment whose set
 * IS the subject -- an operator inspecting a plant model rather than a network
 * over it -- would want this lower, and that is a deliberate trade rather than
 * an oversight.
 */
export const TILES3D_MAX_SCREEN_SPACE_ERROR = 24;

/** The theme's massing colour for a MESH-path set (I3S).
 *  Buildings are ground, not foreground: they sit under the same discs, names
 *  and arcs the basemap recedes behind. A b3dm set keeps the material its
 *  converter emitted -- ``_getMeshColor`` reaches only the ``MeshLayer`` the
 *  MESH tile type builds, and recolouring a scenegraph would take a custom
 *  shader rather than a prop. */
const TILES3D_MESH_COLOR: Record<"light" | "dark", [number, number, number]> = {
  dark: [72, 84, 108],
  light: [196, 202, 214],
};

export interface Tiles3DLayerOptions {
  projectId: string;
  set: string;
  /** Token from ``fetchTiles3dConfig``, naming the set these tiles come from. */
  source: string;
  /** Root tileset path, from the same configuration answer. */
  root: string;
  theme: "light" | "dark";
  /** A building was picked. Given the TILE, for the reason in the module
   *  docstring; the caller turns it into an entity. */
  onPickTile?: (tile: Tiles3DPickedTile) => void;
  /** A tileset or a nested tileset declared who owns its geometry. Called with
   *  the raw ``asset.copyright`` so the caller can accumulate it. A set that
   *  declares nothing yields nothing, which is the ordinary case for geometry
   *  the deployment owns outright. */
  onCredit?: (copyright: unknown) => void;
}

/** The layer id for one source. It carries the token, so a set change REPLACES
 *  the layer rather than mutating it, and every tile the old one had decoded
 *  goes with it. */
export function tiles3dLayerId(source: string): string {
  return `${TILES3D_LAYER_ID}-${source}`;
}

/**
 * Everything handed to the loader, in the ONE shape it actually reads.
 *
 * The perf guardrails are ``Tileset3D`` options, and ``Tile3DLayer`` takes
 * them from ``loadOptions.tileset`` -- it destructures that key out of
 * ``loadOptions`` and spreads it into the ``Tileset3D`` constructor. Set as
 * layer props instead, every one of them is silently ignored and the tileset
 * runs on its own defaults: 32 MB of memory, 64 concurrent requests and a
 * screen-space error of 8. That is the worst kind of guardrail, one that reads
 * as configured in review and does nothing at runtime, so the shape is stated
 * here once and tested.
 *
 * ``fetch`` sits at the top level rather than under ``tileset``, because it is
 * a loaders.gl CORE option: ``Tileset3D`` passes ``loadOptions`` down to every
 * tile's ``load()``, and ``getFetchFunction`` turns the object into a
 * ``fetchFile`` bound to those request options. That is the mechanism by which
 * credentials reach every child request rather than only the root.
 */
export function tiles3dLoadOptions(): Record<string, unknown> {
  return {
    fetch: {
      credentials: "include",
      headers: apiEnvironmentHeaders(),
    },
    tileset: {
      maximumMemoryUsage: TILES3D_MAX_MEMORY_MB,
      maximumScreenSpaceError: TILES3D_MAX_SCREEN_SPACE_ERROR,
      throttleRequests: true,
      maxRequests: TILES3D_MAX_REQUESTS,
    },
  };
}

export function createTiles3dLayer({
  projectId,
  set,
  source,
  root,
  theme,
  onPickTile,
  onCredit,
}: Tiles3DLayerOptions) {
  const meshColor = TILES3D_MESH_COLOR[theme];
  return new Tile3DLayer({
    id: tiles3dLayerId(source),
    data: tiles3dRootUrl(projectId, set, source, root),
    loader: Tiles3DLoader,
    loadOptions: tiles3dLoadOptions(),
    // Picking is on only when someone is listening. A building IS the entity,
    // so a pane that draws a facility in three dimensions and cannot select it
    // has drawn scenery -- but an armed pick with no handler would swallow
    // clicks meant for the dots underneath.
    pickable: Boolean(onPickTile),
    // Real geometry in the analytical overlay. Both halves are still needed
    // inside deck's own depth buffer: without the test a model draws over the
    // buildings standing in front of it, and without the write the ground
    // behind it draws over its own roofs. See ``geoDepth`` for why the MARKS
    // take the opposite stance.
    parameters: GEO_SOLID_PARAMETERS,
    _getMeshColor: () => meshColor,
    // Who owns what is on screen, when the set says so at all. The root
    // tileset carries its own copyright, and a nested tileset carries its own
    // -- a set stitched from several surveys can name an owner that only
    // applies once the camera reaches the ground that survey covers.
    onTilesetLoad: onCredit
      ? (tileset: { tileset?: { asset?: { copyright?: unknown } } }) => {
          onCredit(tileset?.tileset?.asset?.copyright);
        }
      : undefined,
    onTileLoad: onCredit
      ? (tile: { content?: { asset?: { copyright?: unknown } } | null }) => {
          // A tile whose CONTENT is a nested tileset carries that document's
          // asset. A b3dm's content has no asset and yields nothing, which is
          // the ordinary case and is why this is cheap to call per tile.
          onCredit(tile?.content?.asset?.copyright);
        }
      : undefined,
    onClick: onPickTile
      ? (info: { object?: unknown }) => {
          // ``info.object`` is the TILE. ``Tile3DLayer.getPickingInfo``
          // replaces whatever the sublayer resolved with the tile header, and
          // a b3dm sublayer resolves one record per TILE in any case. That
          // ceiling is why the linking is per tile; see the module docstring.
          if (info.object) onPickTile(info.object as Tiles3DPickedTile);
        }
      : undefined,
    onTileError: () => {
      // One tile failing is a hole in the model, not a dead set: the camera
      // moves on and the next pass asks again. Nothing is latched from here,
      // because the loader reports a message rather than a status and cannot
      // tell "the host is not allowlisted" from "that tile is missing". The
      // root probe below is what makes that distinction.
    },
  });
}

/**
 * Ask the proxy for the root tileset once, to learn its STATUS.
 *
 * The loader does not surface a status code on failure, so without this a
 * deployment whose host is not allowlisted and one whose tile server is merely
 * down are the same silent absence in the pane. This request is not wasted
 * work: the proxy answers it with ``Cache-Control: private, max-age=604800``
 * and an ETag, so the loader's own fetch of the same URL a moment later is a
 * browser cache hit.
 */
export async function probeTiles3dRoot(
  projectId: string,
  set: string,
  source: string,
  root: string,
  options: { signal?: AbortSignal; fetchImpl?: typeof fetch } = {},
): Promise<Tiles3DUnavailableReason | "source_changed" | null> {
  const fetchImpl =
    options.fetchImpl ??
    (typeof fetch === "function" ? fetch.bind(globalThis) : undefined);
  if (!fetchImpl) return null;
  let response: Response;
  try {
    response = await fetchImpl(tiles3dRootUrl(projectId, set, source, root), {
      credentials: "include",
      headers: apiEnvironmentHeaders(),
      signal: options.signal,
    });
  } catch {
    // An aborted probe (the pane closed, the set changed) lands here too and
    // must not be reported as a dead set.
    return null;
  }
  if (response.status === TILES3D_SOURCE_CHANGED_STATUS)
    return "source_changed";
  if (response.ok) return null;
  return tiles3dUnavailableReason(response.status);
}
