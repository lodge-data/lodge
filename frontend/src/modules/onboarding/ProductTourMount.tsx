import { lazy, Suspense, useEffect, useRef, useState } from "react";
import { useLocation, useNavigate } from "react-router-dom";

import { useAuth } from "@/providers/AuthProvider";
import { claimWelcome, shouldAutoStartTour, useTourRunning, welcomeOpened } from "./tourStore";

const LazyProductTour = lazy(() =>
  import("./ProductTour").then((module) => ({ default: module.ProductTour })),
);

/** Opens the welcome page the first time a person ever opens a project, once per
 * account, and shows the product tour when they start it from the profile menu.
 * The overlay code loads only when it runs. */
export function ProductTourMount({ projectId }: { projectId: string | null }) {
  const { user } = useAuth();
  const running = useTourRunning();
  const userId = user?.user_id ?? null;
  const navigate = useNavigate();
  const { pathname, search } = useLocation();
  // Where they were headed, so "Finish later" takes them there.
  const headed = useRef("");
  headed.current = pathname + search;
  // Set until the welcome page is on screen, which takes this component away.
  const [opening, setOpening] = useState(false);

  useEffect(() => {
    // Opens even if the person moved on before the answer came back.
    if (!projectId || !userId) return;
    void shouldAutoStartTour(userId).then((first) => {
      if (!first || welcomeOpened(userId)) return;
      // Claimed before the page's code arrives, so a second answer cannot
      // reopen it with itself as the way back.
      claimWelcome(userId);
      setOpening(true);
    });
  }, [projectId, userId]);

  // While the welcome page's code loads, a redirect by the page underneath
  // (a project page moves into the workbench) replaces this one. Each such
  // move opens the welcome page again.
  useEffect(() => {
    const welcome = `/projects/${projectId}/welcome`;
    if (!opening || !projectId || pathname === welcome) return;
    navigate(welcome, {
      replace: true,
      state: { from: headed.current },
    });
  }, [navigate, opening, pathname, projectId, search]);

  if (!running || !projectId || !userId) return null;
  return (
    <Suspense fallback={null}>
      <LazyProductTour />
    </Suspense>
  );
}
