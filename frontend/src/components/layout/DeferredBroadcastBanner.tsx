import { lazy, Suspense, useEffect, useState } from "react";

const LazyBroadcastBanner = lazy(() =>
  import("./BroadcastBanner").then((module) => ({
    default: module.BroadcastBanner,
  })),
);

export function DeferredBroadcastBanner({
  projectId = null,
  initialDelayMs = 0,
}: {
  projectId?: string | null;
  initialDelayMs?: number;
}) {
  if (initialDelayMs <= 0) {
    return <BroadcastBannerLoader projectId={projectId} />;
  }
  return (
    <DelayedBroadcastBanner
      key={initialDelayMs}
      projectId={projectId}
      initialDelayMs={initialDelayMs}
    />
  );
}

function DelayedBroadcastBanner({
  projectId,
  initialDelayMs,
}: {
  projectId: string | null;
  initialDelayMs: number;
}) {
  const [ready, setReady] = useState(false);
  useEffect(() => {
    const handle = window.setTimeout(() => setReady(true), initialDelayMs);
    return () => window.clearTimeout(handle);
  }, [initialDelayMs]);

  if (!ready) return null;
  return <BroadcastBannerLoader projectId={projectId} />;
}

function BroadcastBannerLoader({ projectId }: { projectId: string | null }) {
  return (
    <Suspense fallback={null}>
      <LazyBroadcastBanner projectId={projectId} initialDelayMs={0} />
    </Suspense>
  );
}
