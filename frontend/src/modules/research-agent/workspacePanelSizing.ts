import type { PanelImperativeHandle } from "react-resizable-panels";
import { WORKSPACE_OPEN_SIZE } from "./researchViewConstants";

const WORKSPACE_RESIZE_EPSILON = 1;

type WorkspacePanelHandle = Pick<
  PanelImperativeHandle,
  "expand" | "getSize" | "isCollapsed" | "resize"
>;

/** Whether the panel's layout state is at the open size.
 *
 * Reads layout state, not the DOM: the open transition animates
 * ``flex-grow``, so the element's pixel width lags behind a layout that is
 * already correct. A handle whose Group has not registered yet throws, and
 * the library's pre-registration stub reports 0% while claiming not to be
 * collapsed; both read as "not open". */
export function isWorkspacePanelOpen(
  panel: WorkspacePanelHandle,
  openSize = WORKSPACE_OPEN_SIZE,
): boolean {
  try {
    if (panel.isCollapsed()) return false;
    // NaN (a resize against a zero-width group) fails this comparison.
    return (
      Math.abs(panel.getSize().asPercentage - Number.parseFloat(openSize)) <=
      WORKSPACE_RESIZE_EPSILON
    );
  } catch {
    return false;
  }
}

/** Write the open size and report whether it took.
 *
 * The library resolves "70%" against the measured group width, so a group
 * that has not been laid out (width 0) would turn the write into NaN, or
 * into a 1% sliver through the degenerate zero-width constraints. Nothing is
 * written until the group has a width; the caller retries when it gets one. */
export function applyWorkspaceOpenSize(
  panel: WorkspacePanelHandle,
  groupWidth: number,
  openSize = WORKSPACE_OPEN_SIZE,
): boolean {
  if (isWorkspacePanelOpen(panel, openSize)) return true;
  if (!(groupWidth > 0)) return false;
  try {
    if (panel.isCollapsed()) panel.expand();
    panel.resize(openSize);
  } catch {
    return false;
  }
  return isWorkspacePanelOpen(panel, openSize);
}

/** Open the pane if it is not open yet. ``beforeWrite`` runs only when a
 * write is about to happen (the caller flags the slide animation there), so
 * an already-open pane or an unmeasured group never starts an animation. */
export function openWorkspacePanel(
  panel: WorkspacePanelHandle,
  group: HTMLElement | null,
  beforeWrite: (group: HTMLElement) => void,
  openSize = WORKSPACE_OPEN_SIZE,
): boolean {
  if (isWorkspacePanelOpen(panel, openSize)) return true;
  if (!group || group.clientWidth <= 0) return false;
  beforeWrite(group);
  return applyWorkspaceOpenSize(panel, group.clientWidth, openSize);
}

/** The ``scrollLeft`` that brings ``item`` fully inside ``viewport``, moving
 *  as little as possible: unchanged when it is already in view, aligned to
 *  the near edge otherwise. An item wider than the viewport aligns its
 *  start, so the label stays readable. */
export function scrollLeftToReveal(
  viewport: { scrollLeft: number; clientWidth: number },
  item: { offsetLeft: number; offsetWidth: number },
): number {
  const itemEnd = item.offsetLeft + item.offsetWidth;
  if (
    item.offsetLeft < viewport.scrollLeft ||
    item.offsetWidth > viewport.clientWidth
  ) {
    return item.offsetLeft;
  }
  if (itemEnd > viewport.scrollLeft + viewport.clientWidth) {
    return itemEnd - viewport.clientWidth;
  }
  return viewport.scrollLeft;
}
