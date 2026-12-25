import type { PublicBranding, PublicLanding } from "@/hooks/useBranding";

/** Only `/` and single-segment paths can be a custom domain's landing. */
const CANDIDATE = /^\/(?:[a-z0-9-]+\/?)?$/;

export function isLandingCandidate(pathname: string): boolean {
  return CANDIDATE.test(pathname);
}

/** The page one landing opens: the Apps page, or its app's hosted page. */
export function landingTarget(landing: PublicLanding | undefined): string | null {
  if (!landing) return null;
  if (landing.opens === "apps_page") return "/apps";
  return landing.link ? `/a/${encodeURIComponent(landing.link)}` : null;
}

/** The page a path of this domain opens, or `null`. */
export function landingFor(
  pathname: string,
  branding: Pick<PublicBranding, "landings"> | null | undefined,
): string | null {
  const path =
    pathname.length > 1 ? pathname.replace(/\/$/, "").toLowerCase() : "/";
  return landingTarget(branding?.landings?.find((landing) => landing.path === path));
}
