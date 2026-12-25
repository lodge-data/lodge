import { useCallback, useState } from "react";

export interface SpotlightApi {
  spotlightKeys: Set<string>;
  toggleSpotlight: (key: string) => void;
  clearSpotlight: () => void;
}

/**
 * Shared spotlight state for network surfaces. Toggling a key dims
 * every node whose category isn't in the set. ``clearSpotlight``
 * bails out if the set is already empty so React skips a redundant
 * render.
 */
export function useSpotlight(): SpotlightApi {
  const [spotlightKeys, setSpotlightKeys] = useState<Set<string>>(
    () => new Set(),
  );

  const toggleSpotlight = useCallback((key: string) => {
    setSpotlightKeys((prev) => {
      const next = new Set(prev);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  }, []);

  const clearSpotlight = useCallback(() => {
    setSpotlightKeys((prev) => (prev.size === 0 ? prev : new Set()));
  }, []);

  return { spotlightKeys, toggleSpotlight, clearSpotlight };
}
