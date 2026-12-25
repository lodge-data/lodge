/**
 * Helpers over a pane's view mode.
 *
 * Separate from ``DatasetSwitcher`` (which owns the
 * ``NetworkSourceSelection`` type these operate on) only because a
 * component module cannot also export plain functions without
 * breaking fast refresh. The type imports below are erased, so there
 * is no runtime cycle.
 */

import type {
  NetworkSourceSelection,
  NetworkViewMode,
} from "./DatasetSwitcher";
import type { BinaryCoordinateSpace } from "./network-binary-format";

export interface NetworkViewCapabilities {
  /** The coordinate space a view's artifact is packed in. Every other
   *  "am I geographic?" test in the pane, the loader and the canvas is
   *  this one fact restated, and restating it is how a pane ends up
   *  requesting one space and drawing the other. */
  space: BinaryCoordinateSpace | null;
}

/**
 * What each view mode implies, stated once.
 *
 * A record keyed by the mode rather than a branch, the same shape
 * ``networkViewportTiles`` uses for its per-space constants: adding a
 * third view makes every consumer a compile error instead of a silently
 * unhandled ``else``.
 */
export const NETWORK_VIEW_CAPABILITIES: Record<
  NetworkViewMode,
  NetworkViewCapabilities
> = {
  relational: { space: "projection" },
  geographic: { space: "lnglat" },
  spatial: { space: null },
};

export function viewModeCapabilities(
  view: NetworkViewMode,
): NetworkViewCapabilities {
  return NETWORK_VIEW_CAPABILITIES[view];
}

/** The pane's live view mode. Absent / unsupported reads as
 *  ``relational``, which is what makes every link and snapshot
 *  written before geography existed still resolve. */
export function paneViewMode(source: NetworkSourceSelection): NetworkViewMode {
  if (source.kind !== "ontology") return "relational";
  return source.view === "geographic" || source.view === "spatial"
    ? source.view
    : "relational";
}

/** Whether this source has ontology geometry for a physical view. */
export function supportsPhysicalView(source: NetworkSourceSelection): boolean {
  return source.kind === "ontology";
}

/** Return ``source`` in ``view``. A physical request against a
 *  source that has no placement data returns the source unchanged:
 *  callers check ``supportsPhysicalView`` first so the user gets a
 *  reason rather than a silent no-op. */
export function withViewMode(
  source: NetworkSourceSelection,
  view: NetworkViewMode,
): NetworkSourceSelection {
  if (source.kind !== "ontology") return source;
  return view === "relational"
    ? { kind: "ontology" }
    : { kind: "ontology", view };
}
