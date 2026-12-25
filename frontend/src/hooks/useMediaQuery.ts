import { useCallback, useSyncExternalStore } from "react";

const getServerSnapshot = () => false;

/** Subscribe to a CSS media-query and re-render when it flips.
 * Mirrors the shape of ``useReducedMotion`` so call sites stay
 * uniform. SSR-safe — returns ``false`` when ``window`` is
 * unavailable, then re-evaluates on mount. */
export function useMediaQuery(query: string): boolean {
  const getSnapshot = useCallback(() => {
    if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
      return false;
    }
    return window.matchMedia(query).matches;
  }, [query]);

  const subscribe = useCallback(
    (onStoreChange: () => void) => {
      if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
        return () => {};
      }
      const mql = window.matchMedia(query);
      const handler = () => onStoreChange();
      mql.addEventListener("change", handler);
      return () => mql.removeEventListener("change", handler);
    },
    [query],
  );

  return useSyncExternalStore(subscribe, getSnapshot, getServerSnapshot);
}

/** Tailwind ``md`` breakpoint is 768px. ``true`` below that. */
export function useIsMobile(): boolean {
  return useMediaQuery("(max-width: 767px)");
}
