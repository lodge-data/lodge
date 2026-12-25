import type { NetworkSourceSelection } from "./DatasetSwitcher";

/** Max panes we'll render in the grid. Keeps the canvas count bounded
 *  so the force simulations don't dogpile the main thread. */
export const MAX_GRAPHS = 4;

/** `id` lands in API paths like `/network/mappings/${id}/graph`; guard
 *  against traversal by validating the UUID shape before any id leaves
 *  a caller-supplied blob. Exported so the snapshot codec in
 *  ``NetworkWorkspace`` can apply the same gate to ids coming out of
 *  ``initialData`` / agent commands. */
export const UUID_RE =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** URL token for the geographic view mode. ``relational`` has no
 *  token at all — it is the absence of this one, which is what keeps
 *  every link written before geography existed valid. */
const GEOGRAPHIC_VIEW_TOKEN = "geographic";
const SPATIAL_VIEW_TOKEN = "spatial";

/**
 * Encode one slot's source into a compact URL value.
 *
 *     ontology                          -> "ontology"
 *     ontology on the map               -> "ontology:geographic"
 *     mapping, id=abc, name="My Net"    -> "mapping:abc:My%20Net"
 *     publication, id=xyz, name="Q2"    -> "publication:xyz:Q2"
 *
 * Name is URL-encoded so colons, spaces, etc. in user-chosen labels
 * don't break the split on parse.
 *
 * The view mode is a segment of the SLOT's own token rather than a
 * parallel ``v0..v3`` family, because ``parseGraphsFromParams``
 * compacts the pane array: a slot that fails to decode is dropped,
 * so a parallel family read by index would hand pane N the mode of
 * whichever slot used to be at that index.
 *
 * ``includeView: false`` yields the pane's source identity with the
 * mode stripped — used for React keys, where toggling the map on must
 * not remount the pane and throw away its filters.
 */
export function encodeSource(
  source: NetworkSourceSelection,
  opts: { includeView?: boolean } = {},
): string {
  const includeView = opts.includeView ?? true;
  if (source.kind === "ontology") {
    if (!includeView || !source.view || source.view === "relational") {
      return "ontology";
    }
    return `ontology:${source.view}`;
  }
  return `${source.kind}:${source.id}:${encodeURIComponent(source.name)}`;
}

/** A pane's source identity with the view mode stripped. Stable
 *  across a relational/geographic toggle. */
export function paneIdentityKey(source: NetworkSourceSelection): string {
  return encodeSource(source, { includeView: false });
}

/** Inverse of encodeSource. Returns null for malformed input so the
 *  caller can skip unusable slots without crashing the page.
 *
 *  An absent or unrecognised view segment resolves to relational —
 *  the same rule that makes pre-geography links work also makes a
 *  hand-edited or future-build token degrade to the mode every pane
 *  can render. */
export function decodeSource(
  raw: string | null,
): NetworkSourceSelection | null {
  if (!raw) return null;
  const [kind, id, encodedName] = raw.split(":");
  if (kind === "ontology") {
    if (id === GEOGRAPHIC_VIEW_TOKEN || id === SPATIAL_VIEW_TOKEN) {
      return { kind: "ontology", view: id };
    }
    return { kind: "ontology" };
  }
  if (!id || !UUID_RE.test(id)) return null;
  let name: string;
  try {
    // `decodeURIComponent` throws URIError on malformed input like a
    // bare `%` not followed by two hex digits — keep the documented
    // "null on bad input" contract instead of crashing the route.
    name = encodedName ? decodeURIComponent(encodedName) : "";
  } catch {
    return null;
  }
  if (kind === "mapping") return { kind: "mapping", id, name };
  if (kind === "publication") return { kind: "publication", id, name };
  return null;
}

/**
 * Read the graph list from URL search params. Supports three shapes,
 * tried in priority order:
 *
 * 1. Multi-graph: ?g0=...&g1=...&...&g3=... (up to MAX_GRAPHS).
 * 2. Legacy single-graph: ?source=&id=&name=.
 * 3. Default: [{ kind: "ontology" }] — one ontology pane.
 *
 * Always returns at least one graph. Invalid slots are dropped, which
 * is why each slot carries its own view mode: the returned array is
 * compacted, so pane i is not necessarily slot i.
 */
export function parseGraphsFromParams(
  params: URLSearchParams,
): NetworkSourceSelection[] {
  const graphs: NetworkSourceSelection[] = [];
  for (let i = 0; i < MAX_GRAPHS; i += 1) {
    const decoded = decodeSource(params.get(`g${i}`));
    if (decoded) graphs.push(decoded);
  }
  if (graphs.length > 0) return graphs;

  // Legacy single-graph URL.
  const kind = params.get("source");
  const id = params.get("id");
  const name = params.get("name") ?? "";
  if (kind === "mapping" && id && UUID_RE.test(id))
    return [{ kind: "mapping", id, name }];
  if (kind === "publication" && id && UUID_RE.test(id))
    return [{ kind: "publication", id, name }];

  return [{ kind: "ontology" }];
}

/**
 * Serialize a graph list into URL search params. Writes `g0..gN-1`
 * and strips any legacy `source` / `id` / `name` keys to avoid
 * double-state.
 */
export function writeGraphsToParams(
  graphs: NetworkSourceSelection[],
): Record<string, string> {
  const out: Record<string, string> = {};
  graphs.slice(0, MAX_GRAPHS).forEach((g, i) => {
    out[`g${i}`] = encodeSource(g);
  });
  return out;
}
