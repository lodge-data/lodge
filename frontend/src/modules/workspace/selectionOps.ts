import type React from "react";
import type { AssetDescriptor } from "./api";
import { selectionKey } from "./format";

/** Props for the controlled selection checkbox shared by the row and
 * grid-card.
 *
 * We deliberately do NOT call ``preventDefault()`` on the click to keep
 * the box controlled. That older approach reverts the native toggle
 * after the browser has already flipped it, which desyncs React's
 * internal input value-tracker from the DOM: when the controlled
 * ``checked`` then resolves to the same boolean React believes the node
 * already holds, React skips the DOM write and the just-clicked box is
 * left visually wrong (its checked state stuck opposite the selection).
 *
 * Instead we let the native toggle proceed (so the tracker stays in
 * sync), capture ``shiftKey`` from the ``click`` event — which always
 * fires before the box's change default action — and drive the
 * selection from ``onChange``. ``stopPropagation`` keeps the click from
 * reaching row-level open/inspect handlers. */
export function selectionCheckboxProps(
  asset: AssetDescriptor,
  onToggleSelect?: (asset: AssetDescriptor, shiftKey?: boolean) => void,
) {
  let shiftKey = false;
  return {
    onClick: (e: React.MouseEvent<HTMLInputElement>) => {
      e.stopPropagation();
      shiftKey = e.shiftKey;
    },
    onChange: (e: React.ChangeEvent<HTMLInputElement>) => {
      e.stopPropagation();
      onToggleSelect?.(asset, shiftKey);
      shiftKey = false;
    },
  };
}

/** Result of a selection mutation: the new ``selection`` plus the
 * anchor key to remember for the next shift-click. ``null`` clears
 * the anchor (it's no longer in view). */
export interface SelectionResult {
  selection: Set<string>;
  anchor: string | null;
}

/** Compute the result of toggling one asset, optionally as a
 * shift-click range from the previous anchor.
 *
 *  - Plain toggle: flips just the clicked asset; anchor advances to
 *    this asset (so future shift-clicks pivot here).
 *  - Shift-click with anchor present and asset in ``displayOrder``:
 *    expands the selection to cover every asset between the anchor
 *    and the clicked asset, inclusive. The anchor doesn't move — the
 *    user might shift-click again to expand the same range further.
 *  - Shift-click without a valid anchor: falls back to plain toggle.
 */
export function applyToggle(
  selection: Set<string>,
  asset: AssetDescriptor,
  shiftKey: boolean,
  anchor: string | null,
  displayOrder: AssetDescriptor[],
): SelectionResult {
  const key = selectionKey(asset);
  if (shiftKey && anchor && anchor !== key && displayOrder.length > 0) {
    const fromIdx = displayOrder.findIndex((a) => selectionKey(a) === anchor);
    const toIdx = displayOrder.findIndex((a) => selectionKey(a) === key);
    if (fromIdx >= 0 && toIdx >= 0) {
      const [lo, hi] = fromIdx < toIdx ? [fromIdx, toIdx] : [toIdx, fromIdx];
      const next = new Set(selection);
      for (let i = lo; i <= hi; i++) {
        next.add(selectionKey(displayOrder[i]));
      }
      return { selection: next, anchor };
    }
  }
  const next = new Set(selection);
  if (next.has(key)) next.delete(key);
  else next.add(key);
  return { selection: next, anchor: key };
}

/** Toggle every asset in a group at once. If every asset is already
 * selected the group is cleared; otherwise the missing keys are added
 * (so partial selections expand to full-group). */
export function applyGroupToggle(
  selection: Set<string>,
  groupAssets: AssetDescriptor[],
): Set<string> {
  if (groupAssets.length === 0) return selection;
  const next = new Set(selection);
  const allSelected = groupAssets.every((a) => next.has(selectionKey(a)));
  if (allSelected) {
    for (const a of groupAssets) next.delete(selectionKey(a));
  } else {
    for (const a of groupAssets) next.add(selectionKey(a));
  }
  return next;
}

/** Select every asset in ``displayOrder``. Returns the new selection
 * Set and the anchor (the first asset, so shift-click after select-all
 * has a sensible pivot). */
export function applySelectAll(
  displayOrder: AssetDescriptor[],
): SelectionResult {
  if (displayOrder.length === 0) {
    return { selection: new Set(), anchor: null };
  }
  return {
    selection: new Set(displayOrder.map(selectionKey)),
    anchor: selectionKey(displayOrder[0]),
  };
}
