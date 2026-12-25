/**
 * Light or dark for a hosted app's viewer.
 *
 * A viewer sees, in order: the mode they switched to, the publisher's default,
 * then their device's preference (`prefers-color-scheme`). The switch is
 * remembered in this browser for every hosted app; switching back to what the
 * page would show anyway forgets it, so the page follows the publisher's
 * default or the device again.
 */

import { useCallback, useState } from "react";

import { useMediaQuery } from "@/hooks/useMediaQuery";
import {
  pinnedAppTheme,
  publisherDefaultAppearance,
  type AppThemeSnapshot,
  type PublishedAppTheme,
} from "@/modules/app-workspace/appTheme";

export type Appearance = "light" | "dark";

export const APPEARANCE_STORAGE_KEY = "lodge_public_app_appearance";
export function readStoredAppearance(): Appearance | null {
  try {
    const stored = window.localStorage.getItem(APPEARANCE_STORAGE_KEY);
    return stored === "light" || stored === "dark" ? stored : null;
  } catch {
    // Storage is blocked (private mode, disabled site data): nothing remembered.
    return null;
  }
}

function storeAppearance(value: Appearance | null): void {
  try {
    if (value) window.localStorage.setItem(APPEARANCE_STORAGE_KEY, value);
    else window.localStorage.removeItem(APPEARANCE_STORAGE_KEY);
  } catch {
    // Storage is blocked: the switch still applies to this visit.
  }
}

/**
 * @param publisherDefault What the publisher chose for viewers who have not
 *   switched, or null to follow the device.
 */
function useViewerAppearance(publisherDefault: Appearance | null): {
  appearance: Appearance;
  toggle: () => void;
} {
  const device: Appearance = useMediaQuery("(prefers-color-scheme: dark)")
    ? "dark"
    : "light";
  const [chosen, setChosen] = useState<Appearance | null>(readStoredAppearance);

  const unchosen = publisherDefault ?? device;
  const appearance = chosen ?? unchosen;
  const toggle = useCallback(() => {
    const next: Appearance = appearance === "dark" ? "light" : "dark";
    const remembered = next === unchosen ? null : next;
    storeAppearance(remembered);
    setChosen(remembered);
  }, [appearance, unchosen]);

  return { appearance, toggle };
}

/**
 * The mode a hosted app's page shows for its publication's theme. A pinned
 * theme decides it and offers no switch; otherwise the viewer's appearance
 * applies, starting from the publisher's default.
 */
export function usePublicAppAppearance(published: PublishedAppTheme | null): {
  mode: Appearance;
  pinned: AppThemeSnapshot | null;
  toggle: (() => void) | null;
} {
  const viewer = useViewerAppearance(publisherDefaultAppearance(published));
  const pinned = pinnedAppTheme(published);
  return {
    mode: pinned?.mode ?? viewer.appearance,
    pinned,
    toggle: pinned ? null : viewer.toggle,
  };
}
