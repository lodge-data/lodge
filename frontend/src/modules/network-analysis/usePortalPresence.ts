import { useCallback, useSyncExternalStore } from "react";

/** Tracks whether a portal target currently contains meaningful UI. */
export function usePortalPresence(target: HTMLElement | null): boolean {
  const subscribe = useCallback(
    (notify: () => void) => {
      if (!target) return () => undefined;
      const observer = new MutationObserver(notify);
      observer.observe(target, { childList: true });
      return () => observer.disconnect();
    },
    [target],
  );
  const getSnapshot = useCallback(
    () => Boolean(target?.childElementCount),
    [target],
  );
  return useSyncExternalStore(subscribe, getSnapshot, () => false);
}
