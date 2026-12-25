/**
 * Shared imperative handle each network pane exposes to its parent
 * so an agent-driven command stream can observe + control the active
 * workspace the user is looking at.
 *
 * Two core operations:
 *
 *   - ``getState()`` — JSON-serialisable snapshot of everything the
 *     pane is rendering right now: filters, size/colour/shape, the
 *     selected node, highlighted path, search state, hidden nodes.
 *     The workspace aggregates these into ``contextRef`` so the
 *     agent prompt includes the full live view.
 *
 *   - ``applyCommand(cmd)`` — dispatch a flat, opt-in blob of
 *     settings. Only the keys present in ``cmd`` are touched; absent
 *     keys are left alone. This matches the ``control_network_workspace``
 *     tool's "pass only what you want to change" contract.
 *
 * The command shape intentionally overlaps with the backend
 * ``control_network_workspace`` schema so backend-side additions flow
 * through without a second frontend mapping layer.
 */

import { defineSourceText } from "@/lib/i18n";

import { UUID_RE } from "./graphsUrl";
import type { NetworkFilters } from "./types";
import type { LocalizedText } from "@/lib/i18n";

export interface NetworkPaneHandle {
  getState: () => Record<string, unknown>;
  applyCommand: (
    cmd: Record<string, unknown>,
  ) => void | NetworkCommandResult | Promise<void | NetworkCommandResult>;
}

export interface NetworkCommandResult {
  ok: boolean;
  message?: LocalizedText;
}

/** Controlled ref slot for a single pane in the ``NetworkSurface`` grid.
 *  ``NetworkWorkspace`` owns the outer array; ``NetworkSurface`` hands
 *  a slot ref down to each pane so the handle reaches the caller
 *  without prop drilling. */
export type NetworkPaneHandleRef = (handle: NetworkPaneHandle | null) => void;

/** Validate an agent-supplied id that will flow into an API path
 *  segment. Matches the UUID_RE gate applied to source ids so the
 *  frontend has one consistent contract: every id crossing into a
 *  URL is UUID-shaped, period. Returns ``null`` if the value is not
 *  a usable id. */
export function validateId(value: unknown): string | null {
  return typeof value === "string" && UUID_RE.test(value) ? value : null;
}

/**
 * Every field ``applyCommand`` acts on, so a command that names none of them
 * can say so instead of reporting success and doing nothing.
 *
 * A silent no-op is the worst answer a command surface can give: an app
 * author who nests the fields one level too deep (``{filters: {entity_types}}``
 * rather than ``{entity_types}``) gets ``ok: true`` and an unchanged pane,
 * and nothing anywhere says which of the two is wrong. The list lives beside
 * ``buildFilterPatch`` because that is where the filter half is defined; the
 * handle's own fields are appended by ``useCanvasCommandHandle``.
 */
export const FILTER_COMMAND_FIELDS: readonly string[] = [
  "entity_types",
  "relationship_types",
  "min_mention_count",
  "max_nodes",
  "property_filters",
  "center_entity_id",
  "center_entity_ids",
  "hops",
];

/** Build a ``Partial<NetworkFilters>`` patch from a flat command
 *  blob. Only fields present in ``cmd`` land in the patch; callers
 *  feed the result directly into their own ``loadGraph`` hook. The
 *  magic string ``"null"`` for ``center_entity_id`` resolves to
 *  Python-side ``None`` and is decoded to ``null`` here so the
 *  hook clears the filter cleanly. */
function isPropertyFilterValue(value: unknown): boolean {
  if (!value || typeof value !== "object" || Array.isArray(value)) return false;
  const entry = value as { kind?: unknown; values?: unknown };
  if (
    entry.kind !== "multi" &&
    entry.kind !== "range" &&
    entry.kind !== "daterange"
  ) {
    return false;
  }
  if (entry.values !== undefined) {
    return (
      Array.isArray(entry.values) &&
      entry.values.every((member) => typeof member === "string")
    );
  }
  return true;
}

export function buildFilterPatch(
  cmd: Record<string, unknown>,
): Partial<NetworkFilters> | null {
  const patch: Partial<NetworkFilters> = {};
  let hasAny = false;

  if (Array.isArray(cmd.entity_types)) {
    patch.entity_types = cmd.entity_types as string[];
    hasAny = true;
  }
  if (Array.isArray(cmd.relationship_types)) {
    patch.relationship_types = cmd.relationship_types as string[];
    hasAny = true;
  }
  if (typeof cmd.min_mention_count === "number") {
    patch.min_mention_count = cmd.min_mention_count;
    hasAny = true;
  }
  if (typeof cmd.max_nodes === "number") {
    patch.max_nodes = cmd.max_nodes;
    hasAny = true;
  }
  if ("property_filters" in cmd) {
    const raw = cmd.property_filters;
    if (raw === null) {
      patch.property_filters = {};
      hasAny = true;
    } else if (
      typeof raw === "object" &&
      !Array.isArray(raw) &&
      Object.values(raw as Record<string, unknown>).every(isPropertyFilterValue)
    ) {
      patch.property_filters = raw as NetworkFilters["property_filters"];
      hasAny = true;
    } else {
      // The serializer (not the API) is the next consumer, and it drops or
      // throws on malformed shapes rather than erroring -- so the command
      // layer is the ONE place a bad filter can fail loudly.
      throw new Error(
        defineSourceText(
          "property_filters entries must be '{'kind: \"multi\", values: string[]'}' or '{'kind: \"range\"|\"daterange\", min?, max?'}'",
        ),
      );
    }
  }
  // ``center_entity_id`` (string | string[] | null, the wire name agents
  // and old snapshots use) and ``center_entity_ids`` (what new snapshots
  // record) both normalize to the array field. Multiple centers union
  // their neighbourhoods server-side.
  const rawCenters =
    "center_entity_ids" in cmd
      ? cmd.center_entity_ids
      : "center_entity_id" in cmd
        ? cmd.center_entity_id
        : undefined;
  if (rawCenters !== undefined) {
    if (rawCenters === null || rawCenters === "null") {
      patch.center_entity_ids = [];
      hasAny = true;
    } else {
      const candidates = Array.isArray(rawCenters) ? rawCenters : [rawCenters];
      const ids = candidates
        .map((candidate) => validateId(candidate))
        .filter((id): id is string => Boolean(id));
      if (ids.length > 0 || candidates.length === 0) {
        // Canonical form (sorted, deduped) so [a, b] and [b, a] compare
        // equal downstream instead of forcing a spurious refetch; the
        // backend canonicalizes its cache token the same way.
        patch.center_entity_ids = Array.from(new Set(ids)).sort();
        hasAny = true;
      }
    }
  }
  if (typeof cmd.hops === "number") {
    patch.hops = cmd.hops;
    hasAny = true;
  }

  return hasAny ? patch : null;
}
