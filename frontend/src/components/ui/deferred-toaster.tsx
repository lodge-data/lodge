import { lazy, Suspense, useEffect, useState, type ComponentProps } from "react";

const LazyToaster = lazy(() =>
  import("@/components/ui/sonner").then((module) => ({
    default: module.Toaster,
  })),
);
const LazySonnerToastBridge = lazy(() =>
  import("@/components/ui/sonner-toast-bridge").then((module) => ({
    default: module.SonnerToastBridge,
  })),
);

type DeferredToasterProps = ComponentProps<typeof LazyToaster>;

export function DeferredToaster(props: DeferredToasterProps) {
  const [enabled, setEnabled] = useState(false);

  useEffect(() => {
    if (enabled) return;
    const wake = () => setEnabled(true);
    const timeout = window.setTimeout(wake, 2500);
    const options = { once: true, passive: true } as const;
    window.addEventListener("pointerdown", wake, options);
    window.addEventListener("keydown", wake, { once: true });
    window.addEventListener("focusin", wake, { once: true });
    return () => {
      window.clearTimeout(timeout);
      window.removeEventListener("pointerdown", wake);
      window.removeEventListener("keydown", wake);
      window.removeEventListener("focusin", wake);
    };
  }, [enabled]);

  if (!enabled) return null;
  return (
    <Suspense fallback={null}>
      <LazyToaster {...props} />
      <LazySonnerToastBridge />
    </Suspense>
  );
}
