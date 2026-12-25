/**
 * On a tenant's custom domain, a path mapped to an app opens that app.
 *
 * The public branding of the host lists the domain's landings (path and hosted
 * link). Before the signed-in app renders, a visit to `/` or `/<slug>` that
 * matches one is replaced by the app's hosted page, which signs the member in
 * through this host and reads as them. Any other path, any other host, or a
 * failed branding read renders the app as usual. A fresh cached branding copy
 * decides at once, so Lodge's own hosts never wait on the network here.
 */

import { useEffect, useState, type ReactNode } from "react";
import {
  cachedPublicBranding,
  loadPublicBranding,
  type PublicBranding,
} from "@/hooks/useBranding";
import { isLandingCandidate, landingFor } from "@/lib/customDomainLanding";

type GateState =
  { kind: "settled" } | { kind: "pending" } | { kind: "open"; target: string };

function decide(branding: PublicBranding | null | undefined): GateState {
  const target = landingFor(window.location.pathname, branding);
  return target === null ? { kind: "settled" } : { kind: "open", target };
}

export function CustomDomainLandingGate({ children }: { children: ReactNode }) {
  const [state, setState] = useState<GateState>(() => {
    if (!isLandingCandidate(window.location.pathname))
      return { kind: "settled" };
    const cached = cachedPublicBranding();
    return cached === undefined ? { kind: "pending" } : decide(cached);
  });

  useEffect(() => {
    if (state.kind === "open") {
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

  return state.kind === "settled" ? (
    <>{children}</>
  ) : (
    <div className="h-dvh w-full bg-background" aria-busy="true" />
  );
}
