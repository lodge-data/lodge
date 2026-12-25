/**
 * Resolution of the agent's ``view_mode`` field against the live pane
 * list. Split out of ``NetworkSurface`` so it stays testable without
 * dragging the whole pane tree (and a WebGL canvas) into the test
 * environment.
 *
 * Applied by the surface rather than by the pane's imperative handle
 * because the mode lives on the pane DESCRIPTOR in ``graphs[]``, not
 * inside the pane's own state — routing it through ``applyCommand``
 * would change what the canvas draws without changing what the URL
 * and the persisted snapshot say the pane is.
 */

import { toast } from "sonner";
import { sourceText, type I18nContextValue } from "@/lib/i18n";
import type {
  NetworkSourceSelection,
  NetworkViewMode,
} from "./DatasetSwitcher";
import {
  paneViewMode,
  supportsPhysicalView,
  withViewMode,
} from "./networkViewMode";

/** Narrow an agent-supplied ``view_mode`` value. */
export function parseViewMode(value: unknown): NetworkViewMode | null {
  return value === "relational" || value === "geographic" || value === "spatial"
    ? value
    : null;
}

/**
 * Apply ``cmd.view_mode`` to the target pane.
 *
 * Commands that create or replace a pane carry the mode inside
 * ``source_spec.view`` instead (the tool folds a top-level
 * ``view_mode`` into the spec for those actions). Both are skipped
 * here: the pane this call would target either does not exist yet
 * (``add_pane``) or is about to be overwritten by the lifecycle step
 * that runs immediately after (``set_source``). Same for the
 * workspace-wide short-circuits, which discard ``graphs`` wholesale.
 */
export function applyViewModeCommand(
  cmd: Record<string, unknown>,
  graphs: NetworkSourceSelection[],
  activeIndex: number,
  onSourceChangeAt: (index: number, next: NetworkSourceSelection) => void,
  translate: I18nContextValue["t"] = sourceText,
): void {
  if (!("view_mode" in cmd)) return;
  if (cmd.action === "add_pane" || cmd.action === "set_source") return;
  if (cmd.reset_all || cmd.close) return;
  const mode = parseViewMode(cmd.view_mode);
  if (!mode) {
    toast.error(translate("Unknown network view mode"));
    return;
  }
  const index =
    typeof cmd.pane_index === "number" ? cmd.pane_index : activeIndex;
  const target: NetworkSourceSelection | undefined = graphs[index];
  if (!target) {
    toast.error(translate("Cannot set the view mode of that network pane"));
    return;
  }
  if (mode !== "relational" && !supportsPhysicalView(target)) {
    toast.error(
      translate("Physical views are only available for the ontology graph"),
    );
    return;
  }
  if (paneViewMode(target) === mode) return;
  onSourceChangeAt(index, withViewMode(target, mode));
}
