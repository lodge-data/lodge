import { BASE_URL } from "@/api/client";
import { readStored, writeStored } from "@/modules/app-workspace/publicAppSignIn";

/**
 * A published app's "Built with Lodge" badge: what its link carries to Lodge
 * signup, and the events that say it was seen or clicked.
 *
 * The link names the app only by its id and an opaque referral code, never
 * by its name, its organization or the viewer.
 */

export const LODGE_SIGNUP_URL = "https://lodgelabs.ai/signup.html";

export interface PublicAppBadge {
  /** The app's opaque referral code, or null when the app has none yet. */
  referral_code: string | null;
  app_id: string;
  /** The campaign tags the app's managers set; `null` keeps each default. */
  utm_source: string | null;
  utm_campaign: string | null;
}

export type BadgeSurface = "chrome" | "sign_in";

/** The badge a manifest or sign-in answer carries; `null` when hidden or absent. */
export function parsePublicAppBadge(value: unknown): PublicAppBadge | null {
  if (!value || typeof value !== "object") return null;
  const record = value as Record<string, unknown>;
  const appId = record.app_id;
  if (typeof appId !== "string" || !appId) return null;
  return {
    referral_code: textOrNull(record.referral_code),
    app_id: appId,
    utm_source: textOrNull(record.utm_source),
    utm_campaign: textOrNull(record.utm_campaign),
  };
}

function textOrNull(value: unknown): string | null {
  return typeof value === "string" && value ? value : null;
}

/** The signup link the badge and the "build your own" line open. */
export function badgeHref(badge: PublicAppBadge): string {
  const url = new URL(LODGE_SIGNUP_URL);
  url.searchParams.set("utm_source", badge.utm_source ?? "built_with_lodge");
  url.searchParams.set("utm_medium", "app_badge");
  url.searchParams.set("utm_campaign", badge.utm_campaign ?? badge.app_id);
  if (badge.referral_code) url.searchParams.set("ref", badge.referral_code);
  return url.toString();
}

/**
 * Tell Lodge the badge was seen or clicked. Fire and forget: the request
 * outlives a click that opens a new tab, and a failure never reaches the page.
 */
export function reportBadgeEvent(
  link: string,
  action: "viewed" | "clicked",
  surface: BadgeSurface,
): void {
  void fetch(`${BASE_URL}/public-apps/${encodeURIComponent(link)}/badge-events`, {
    method: "POST",
    credentials: "omit",
    keepalive: true,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ action, surface }),
  }).catch((cause: unknown) => {
    console.warn("[badge] event not recorded", cause);
  });
}

const VIEWED_KEY = "lodge:badge-viewed:";

/**
 * Report a view once per browser tab session for each app and surface.
 * Without session storage (private modes, blocked storage) every load reports.
 */
export function reportBadgeViewOnce(
  link: string,
  badge: PublicAppBadge,
  surface: BadgeSurface,
  storage: Pick<Storage, "getItem" | "setItem" | "removeItem"> | null,
): void {
  const key = `${VIEWED_KEY}${badge.app_id}:${surface}`;
  if (storage) {
    if (readStored(storage, key)) return;
    writeStored(storage, key, "1");
  }
  reportBadgeEvent(link, "viewed", surface);
}

/** This tab's session storage, or null where reading it throws. */
export function sessionStorageOrNull(): Storage | null {
  try {
    return window.sessionStorage;
  } catch {
    return null;
  }
}
