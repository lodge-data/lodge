import { lazy, Suspense, useEffect } from "react";

import { useAuth } from "@/providers/AuthProvider";
import {
  requestTourStart,
  shouldAutoStartTour,
  useTourRunning,
} from "./tourStore";

const LazyProductTour = lazy(() =>
  import("./ProductTour").then((module) => ({ default: module.ProductTour })),
);

/** Starts the walkthrough the first time a person ever opens a project, once
 * no guiding surface such as "Start from an app" is on screen, and shows it
 * whenever it is running there. The overlay code loads only when it runs. */
export function ProductTourMount({ projectId }: { projectId: string | null }) {
  const { user } = useAuth();
  const running = useTourRunning();
  const userId = user?.user_id ?? null;

  useEffect(() => {
    // Starts even if the person left this project before the answer came back.
    if (!projectId || !userId) return;
    void shouldAutoStartTour(userId).then((start) => {
      if (start) requestTourStart();
    });
  }, [projectId, userId]);

  if (!running || !projectId || !userId) return null;
  return (
    <Suspense fallback={null}>
      <LazyProductTour />
    </Suspense>
  );
}
