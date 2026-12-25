import { defineSourceText } from "@/lib/i18n";
import { useEffect, useMemo, useState } from "react";
import { BASE_URL } from "@/api/client";
import { useAuth } from "@/providers/AuthProvider";

export interface PublicBranding {
  display_name: string | null;
  logo_url: string | null;
  primary_color: string | null;
  accent_color: string | null;
  background_color: string | null;
  foreground_color: string | null;
  card_color: string | null;
  muted_color: string | null;
  border_color: string | null;
  destructive_color: string | null;
  support_email: string | null;
  default_locale: string | null;
  default_theme: string | null;
  /** The verified custom domain this page was opened on, if any. */
  custom_domain?: string | null;
  /** The organization's slug, which names it on its Apps page; set with `custom_domain`. */
  organization_slug?: string | null;
  /** Paths of that domain that open the Apps page or an app published for the organization. */
  landings?: PublicLanding[];
}

export interface PublicLanding {
  path: string;
  /** `app` opens the hosted app at `link`; `apps_page` opens the Apps page. */
  opens?: "app" | "apps_page";
  link?: string | null;
}

const BRANDING_CACHE_KEY_PREFIX = "lodge.publicBranding";
const BRANDING_CACHE_FRESH_MS = 10 * 60 * 1000;
const BRANDING_CACHE_MAX_AGE_MS = 24 * 60 * 60 * 1000;

interface BrandingRequest {
  cacheKey: string | null;
  credentials: RequestCredentials;
  url: string;
}

interface BrandingCacheEntry {
  storedAt: number;
  value: PublicBranding | null;
}

interface BrandingState {
  cacheKey: string | null;
  error: string | null;
  value: PublicBranding | null;
}

function brandingRequest(
  tenantId: string | null | undefined,
): BrandingRequest | null {
  if (typeof window === "undefined") return null;
  if (tenantId) {
    return {
      cacheKey: `${BRANDING_CACHE_KEY_PREFIX}:${window.location.origin}:${BASE_URL}:tenant:${tenantId}`,
      credentials: "include",
      url: `${BASE_URL}/branding/current`,
    };
  }
  return {
    cacheKey: `${BRANDING_CACHE_KEY_PREFIX}:${window.location.origin}:${BASE_URL}:public`,
    credentials: "omit",
    url: `${BASE_URL}/branding`,
  };
}

function parseBrandingCache(
  raw: string | null,
  now = Date.now(),
): BrandingCacheEntry | null {
  if (!raw) return null;
  try {
    const parsed = JSON.parse(raw) as Partial<BrandingCacheEntry>;
    if (
      typeof parsed.storedAt !== "number" ||
      now - parsed.storedAt > BRANDING_CACHE_MAX_AGE_MS ||
      !("value" in parsed)
    ) {
      return null;
    }
    return { storedAt: parsed.storedAt, value: parsed.value ?? null };
  } catch {
    return null;
  }
}

function readCachedBranding(key: string | null): BrandingCacheEntry | null {
  if (!key) return null;
  try {
    return parseBrandingCache(window.localStorage.getItem(key));
  } catch {
    return null;
  }
}

function writeCachedBranding(key: string | null, value: PublicBranding | null): void {
  if (!key) return;
  try {
    window.localStorage.setItem(
      key,
      JSON.stringify({
        storedAt: Date.now(),
        value,
      } satisfies BrandingCacheEntry),
    );
  } catch {
    // Branding cache is a performance hint; storage failures must not affect app load.
  }
}

function fetchBranding(
  request: BrandingRequest,
  force = false,
): Promise<{ data: PublicBranding | null; error: string | null }> {
  const cached = readCachedBranding(request.cacheKey);
  if (
    !force &&
    cached &&
    Date.now() - cached.storedAt <= BRANDING_CACHE_FRESH_MS
  ) {
    return Promise.resolve({ data: cached.value, error: null });
  }
  return fetch(request.url, { credentials: request.credentials })
    .then((res) => {
      if (res.status === 404) return null;
      if (!res.ok) {
        throw new Error(defineSourceText("Branding request failed with status {value0}", { value0: res.status }));
      }
      return res.json() as Promise<PublicBranding>;
    })
    .then((data) => {
      writeCachedBranding(request.cacheKey, data);
      return { data, error: null };
    })
    .catch((err) => {
      return {
        data: null,
        error: err instanceof Error ? err.message : defineSourceText("Branding request failed"),
      };
    });
}

/**
 * This host's public branding outside React (the custom-domain landing gate
 * runs before the signed-in app). A fresh cached copy answers at once and
 * the network is asked only without one; both share `useBranding`'s cache.
 */
export function cachedPublicBranding(): PublicBranding | null | undefined {
  const request = brandingRequest(null);
  const cached = readCachedBranding(request?.cacheKey ?? null);
  if (cached === null || Date.now() - cached.storedAt > BRANDING_CACHE_FRESH_MS) {
    return undefined;
  }
  return cached.value;
}

export async function loadPublicBranding(): Promise<PublicBranding | null> {
  const request = brandingRequest(null);
  if (request === null) return null;
  return (await fetchBranding(request, true)).data;
}

export function useBrandingState(): {
  branding: PublicBranding | null;
  error: string | null;
} {
  const { user } = useAuth();
  const request = useMemo(() => brandingRequest(user?.tenant_id), [user?.tenant_id]);
  const [state, setState] = useState<BrandingState>(() => {
    const cacheKey = request?.cacheKey ?? null;
    return {
      cacheKey,
      error: null,
      value: readCachedBranding(cacheKey)?.value ?? null,
    };
  });
  const visibleCacheKey = request?.cacheKey ?? null;
  const cachedValue = readCachedBranding(visibleCacheKey)?.value ?? null;
  const branding = state.cacheKey === visibleCacheKey ? state.value : cachedValue;
  const error = state.cacheKey === visibleCacheKey ? state.error : null;
  useEffect(() => {
    if (request === null) return;
    let cancelled = false;
    const cached = readCachedBranding(request.cacheKey);
    const hasFreshCachedBranding =
      cached !== null && Date.now() - cached.storedAt <= BRANDING_CACHE_FRESH_MS;
    const timeout = hasFreshCachedBranding
      ? window.setTimeout(() => {
          void fetchBranding(request, true).then(({ data, error }) => {
            if (cancelled) return;
            setState({
              cacheKey: request.cacheKey,
              error,
              value: error ? (cached?.value ?? null) : data,
            });
          });
        }, 1500)
      : null;

    if (timeout !== null) {
      return () => {
        cancelled = true;
        window.clearTimeout(timeout);
      };
    }

    fetchBranding(request).then(({ data, error }) => {
      if (cancelled) return;
      setState({
        cacheKey: request.cacheKey,
        error,
        value: error ? (cached?.value ?? null) : data,
      });
    });
    return () => {
      cancelled = true;
    };
  }, [request]);
  return { branding, error };
}

export function useBranding(): PublicBranding | null {
  return useBrandingState().branding;
}

/** Convert #rrggbb hex to an oklch() CSS string.
 * The CSS theme uses oklch() values directly (Tailwind v4/shadcn v4).
 * Raw HSL components are not valid colors in this context. */
export function hexToOklchString(hex: string): string | null {
  const m = /^#([0-9a-f]{6})$/i.exec(hex.trim());
  if (!m) return null;
  const toLinear = (c: number) =>
    c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  const r = toLinear(parseInt(m[1].slice(0, 2), 16) / 255);
  const g = toLinear(parseInt(m[1].slice(2, 4), 16) / 255);
  const b = toLinear(parseInt(m[1].slice(4, 6), 16) / 255);
  const x = 0.4124564 * r + 0.3575761 * g + 0.1804375 * b;
  const y = 0.2126729 * r + 0.7151522 * g + 0.072175 * b;
  const z = 0.0193339 * r + 0.119192 * g + 0.9503041 * b;
  const l_ = Math.cbrt(0.8189330101 * x + 0.3618667424 * y - 0.1288597137 * z);
  const m_ = Math.cbrt(0.0329845436 * x + 0.9293118715 * y + 0.0361456387 * z);
  const s_ = Math.cbrt(0.0482003018 * x + 0.2643662691 * y + 0.633851707 * z);
  const L = 0.2104542553 * l_ + 0.793617785 * m_ - 0.0040720468 * s_;
  const a = 1.9779984951 * l_ - 2.428592205 * m_ + 0.4505937099 * s_;
  const bL = 0.0259040371 * l_ + 0.7827717662 * m_ - 0.808675766 * s_;
  const C = Math.sqrt(a * a + bL * bL);
  let H = (Math.atan2(bL, a) * 180) / Math.PI;
  if (H < 0) H += 360;
  return `oklch(${L.toFixed(4)} ${C.toFixed(4)} ${H.toFixed(2)})`;
}

/** Compute an appropriate foreground for a given hex primary:
 * dark text on light primaries, light text on dark primaries. */
export function primaryForeground(hex: string): string {
  const m = /^#([0-9a-f]{6})$/i.exec(hex.trim());
  if (!m) return "oklch(0.985 0.002 247.858)";
  const toLinear = (c: number) =>
    c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  const r = toLinear(parseInt(m[1].slice(0, 2), 16) / 255);
  const g = toLinear(parseInt(m[1].slice(2, 4), 16) / 255);
  const b = toLinear(parseInt(m[1].slice(4, 6), 16) / 255);
  const lum = 0.2126 * r + 0.7152 * g + 0.0722 * b;
  return lum > 0.18
    ? "oklch(0.205 0.014 285.823)"
    : "oklch(0.985 0.002 247.858)";
}
