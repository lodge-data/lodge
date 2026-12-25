import { useEffect, useState } from "react";

/** Tracks the OS-level ``prefers-reduced-motion`` setting. CSS
 * already neutralizes ``animation-duration``/``transition-duration``
 * globally via the rule in ``index.css``; this hook covers the
 * gap left by JavaScript-driven motion (canvas redraw loops,
 * force-simulation cooldown ticks, programmatic scroll/zoom
 * tweens) where CSS rules don't reach. */
const QUERY = "(prefers-reduced-motion: reduce)";

export function useReducedMotion(): boolean {
  const [prefersReduced, setPrefersReduced] = useState<boolean>(() => {
    if (typeof window === "undefined" || !("matchMedia" in window)) {
      return false;
    }
    return window.matchMedia(QUERY).matches;
  });

  useEffect(() => {
    if (typeof window === "undefined" || !("matchMedia" in window)) return;
    const mql = window.matchMedia(QUERY);
    const handler = (event: MediaQueryListEvent) =>
      setPrefersReduced(event.matches);
    mql.addEventListener("change", handler);
    return () => mql.removeEventListener("change", handler);
  }, []);

  return prefersReduced;
}
