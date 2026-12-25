import { useState } from "react";

/**
 * Tracks a section's active sub-tab while following inbound navigate requests.
 * When the deep-link `navTab` changes to a valid tab, the active tab syncs to
 * it during render (React's sanctioned alternative to a setState-in-effect
 * sync). `initial` seeds the first paint when `navTab` is absent or invalid.
 *
 * Lives apart from SubTabBar so that file can stay a fast-refresh-clean
 * component module.
 */
export function useNavSyncedTab<K extends string>(
  navTab: string | undefined,
  isValid: (value: string | undefined) => value is K,
  initial: K,
): [K, (key: K) => void] {
  const [activeTab, setActiveTab] = useState<K>(
    isValid(navTab) ? navTab : initial,
  );
  const [lastNavTab, setLastNavTab] = useState(navTab);
  if (navTab !== lastNavTab) {
    setLastNavTab(navTab);
    if (isValid(navTab)) setActiveTab(navTab);
  }
  return [activeTab, setActiveTab];
}
