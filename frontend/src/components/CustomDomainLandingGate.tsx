/**
 * On a tenant's custom domain or self-serve app subdomain, a path mapped to an
 * app renders that app directly at the current URL (keeping `/` clean instead
 * of redirecting to `/a/exapp_...`). A landing mapped to the organization's
 * Apps page redirects to `/apps`. Any other path, any other host, or a failed
 * branding read renders the signed-in app as usual.
 */

import { lazy, Suspense, useEffect, useState, type ReactNode } from "react";
import {
  cachedPublicBranding,
  loadPublicBranding,
  type PublicBranding,
} from "@/hooks/useBranding";
import {
  isLandingCandidate,
  landingResolutionFor,
} from "@/lib/customDomainLanding";

const PublicAppView = lazy(() =>
  import("@/pages/PublicAppPage").then((module) => ({
    default: module.PublicAppView,
  })),
);

type GateState =
  | { kind: "settled" }
  | { kind: "pending" }
  | { kind: "redirect"; target: string }
  | { kind: "app"; link: string };

function decide(branding: PublicBranding | null | undefined): GateState {
  const resolved = landingResolutionFor(window.location.pathname, branding);
  if (resolved === null) return { kind: "settled" };
  if (resolved.kind === "apps_page") {
    return { kind: "redirect", target: "/apps" };
  }
  return { kind: "app", link: resolved.link };
}

export function CustomDomainLandingGate({ children }: { children: ReactNode }) {
  const [state, setState] = useState<GateState>(() => {
    if (!isLandingCandidate(window.location.pathname)) {
      return { kind: "settled" };
    }
    const cached = cachedPublicBranding();
    return cached === undefined ? { kind: "pending" } : decide(cached);
  });

  useEffect(() => {
    if (state.kind === "redirect") {
      window.location.replace(state.target + window.location.search);
      return;
    }
    if (state.kind !== "pending") return;
    let cancelled = false;
    void loadPublicBranding().then((branding) => {
      if (!cancelled) setState(decide(branding));
    });
    return () => {
      cancelled = true;
    };
  }, [state]);

  if (state.kind === "app") {
    return (
      <Suspense fallback={<div className="h-dvh w-full bg-background" aria-busy="true" />}>
        <PublicAppView token={state.link} />
      </Suspense>
    );
  }

  return state.kind === "settled" ? (
    <>{children}</>
  ) : (
    <div className="h-dvh w-full bg-background" aria-busy="true" />
  );
}
