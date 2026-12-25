/**
 * Publishes the owning pane's view mode to everything rendered inside
 * it (body, canvas, filter portal, detail portal).
 *
 * Context rather than a prop because the mode has to reach the canvas
 * and the two portalled sidebars, which sit at different depths under
 * different body components; threading a prop through every one of
 * them would mean every intermediate component grows a field it does
 * not use.
 *
 * The mode is owned by the pane descriptor in ``graphs[]`` (see
 * ``DatasetSwitcher.NetworkSourceSelection``), so it is URL-encoded,
 * snapshot-persisted, and agent-settable. This module is only the
 * read path; ``NetworkGraphPane`` is the only writer.
 */

import { createContext, useContext } from "react";
import type { NetworkViewMode } from "./DatasetSwitcher";

export const NetworkPaneViewModeContext =
  createContext<NetworkViewMode>("relational");

/** The view mode of the pane this component is rendered inside.
 *  ``relational`` outside any pane — a component mounted outside the
 *  grid has no map to draw on, so that is the correct default rather
 *  than an error. */
export function useNetworkPaneViewMode(): NetworkViewMode {
  return useContext(NetworkPaneViewModeContext);
}
