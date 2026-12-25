import { lazy, Suspense, useEffect, useState } from "react";

const BrandingEffects = lazy(() =>
  import("./BrandingEffects").then((module) => ({
    default: module.BrandingEffects,
  })),
);

export function DeferredBrandingEffects() {
  const [enabled, setEnabled] = useState(false);

  useEffect(() => {
    const schedule =
      typeof window.requestIdleCallback === "function"
        ? (callback: IdleRequestCallback) =>
            window.requestIdleCallback(callback, { timeout: 1500 })
        : (callback: IdleRequestCallback) =>
            window.setTimeout(
              () =>
                callback({
                  didTimeout: false,
                  timeRemaining: () => 0,
                } as IdleDeadline),
              0,
            );
    const cancel =
      typeof window.cancelIdleCallback === "function"
        ? (handle: number) => window.cancelIdleCallback(handle)
        : window.clearTimeout;
    const handle = schedule(() => setEnabled(true));
    return () => cancel(handle);
  }, []);

  return enabled ? (
    <Suspense fallback={null}>
      <BrandingEffects />
    </Suspense>
  ) : null;
}
