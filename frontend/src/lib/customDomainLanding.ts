import type { PublicBranding, PublicLanding } from "@/hooks/useBranding";

/** Only `/` and single-segment paths can be a custom domain's landing. */
const CANDIDATE = /^\/(?:[a-z0-9-]+\/?)?$/;

export type ResolvedLandingTarget =
  | { kind: "app"; link: string }
  | { kind: "apps_page" };

export function isLandingCandidate(pathname: string): boolean {
  return CANDIDATE.test(pathname);
}

/** The resolved landing for one entry, or `null` when it opens nothing. */
export function landingResolution(
  landing: PublicLanding | undefined,
): ResolvedLandingTarget | null {
  if (!landing) return null;
  if (landing.opens === "apps_page") return { kind: "apps_page" };
  return landing.link ? { kind: "app", link: landing.link } : null;
}

/** The resolved landing for a path of this domain, or `null`. */
export function landingResolutionFor(
  pathname: string,
  branding: Pick<PublicBranding, "landings"> | null | undefined,
): ResolvedLandingTarget | null {
  const path =
    pathname.length > 1 ? pathname.replace(/\/$/, "").toLowerCase() : "/";
  return landingResolution(
    branding?.landings?.find((landing) => landing.path === path),
  );
}

/** The page one landing opens: the Apps page, or its app's hosted page. */
export function landingTarget(landing: PublicLanding | undefined): string | null {
  const resolved = landingResolution(landing);
  if (!resolved) return null;
  return resolved.kind === "apps_page"
    ? "/apps"
    : `/a/${encodeURIComponent(resolved.link)}`;
}

/** The page a path of this domain opens, or `null`. */
export function landingFor(
  pathname: string,
  branding: Pick<PublicBranding, "landings"> | null | undefined,
): string | null {
  const resolved = landingResolutionFor(pathname, branding);
  if (!resolved) return null;
  return resolved.kind === "apps_page"
    ? "/apps"
    : `/a/${encodeURIComponent(resolved.link)}`;
}
