import { parseAppLogo } from "./appLogo";

export const APP_THEME_TOKEN_NAMES = [
  "--radius",
  "--background",
  "--foreground",
  "--card",
  "--card-foreground",
  "--popover",
  "--popover-foreground",
  "--primary",
  "--primary-foreground",
  "--secondary",
  "--secondary-foreground",
  "--muted",
  "--muted-foreground",
  "--accent",
  "--accent-foreground",
  "--destructive",
  "--border",
  "--input",
  "--ring",
  "--chart-1",
  "--chart-2",
  "--chart-3",
  "--chart-4",
  "--chart-5",
  "--sidebar",
  "--sidebar-foreground",
  "--sidebar-primary",
  "--sidebar-primary-foreground",
  "--sidebar-accent",
  "--sidebar-accent-foreground",
  "--sidebar-border",
  "--sidebar-ring",
  "--font-geist-sans",
  "--font-geist-mono",
] as const;

export type AppThemeTokenName = (typeof APP_THEME_TOKEN_NAMES)[number];

/** The theme an app frame or network pane renders with: one resolved mode. */
export interface AppThemeSnapshot {
  mode: "light" | "dark";
  tone: "neutral" | "warm";
  tokens: Partial<Record<AppThemeTokenName, string>>;
}

/** ``system`` leaves light or dark to the viewer; ``light`` or ``dark`` names one. */
export type ThemeMode = "system" | "light" | "dark";

/**
 * How a publication is themed. ``system`` follows each viewer's light or dark
 * choice with Lodge's own palette and carries no tokens; it may name the
 * ``default_appearance`` a viewer sees before switching (``system``, or absent,
 * follows their device). ``light`` and ``dark`` pin one mode, with the token
 * values captured when it was published (the publisher's look, tenant
 * branding included), and carry no default.
 */
export interface PublishedAppTheme {
  mode: ThemeMode;
  tone: "neutral" | "warm";
  tokens: Partial<Record<AppThemeTokenName, string>>;
  default_appearance?: ThemeMode;
  /** Custom browser tab favicon as a sanitized inline `data:image/` URL. */
  favicon?: string;
}

/** A published theme that leaves light or dark to each viewer, opening in
 *  `defaultAppearance` until they switch. */
export function viewerChosenAppTheme(
  tone: AppThemeSnapshot["tone"],
  defaultAppearance: ThemeMode,
): PublishedAppTheme {
  return { mode: "system", tone, tokens: {}, default_appearance: defaultAppearance };
}

/** The snapshot a publication pinned, or null when each viewer chooses. A
 *  theme with no recognizable mode is treated as the viewer's choice. */
export function pinnedAppTheme(
  theme: PublishedAppTheme | null | undefined,
): AppThemeSnapshot | null {
  if (theme?.mode !== "light" && theme?.mode !== "dark") return null;
  return theme as AppThemeSnapshot;
}

/** The mode a viewer-chosen publication opens in before the viewer switches,
 *  or null to follow the viewer's device. */
export function publisherDefaultAppearance(
  theme: PublishedAppTheme | null | undefined,
): AppThemeSnapshot["mode"] | null {
  const preferred = theme?.mode === "system" ? theme.default_appearance : undefined;
  return preferred === "light" || preferred === "dark" ? preferred : null;
}

/** The longest theme token value a frame accepts. */
export const MAX_THEME_VALUE_CHARS = 512;

const TOKEN_NAMES: ReadonlySet<string> = new Set(APP_THEME_TOKEN_NAMES);
/** Values that could make the host page fetch something: images, urls, CSS escapes. */
const FETCHING_VALUE = /url|image|src\(|\\/i;

/**
 * A publication's theme read from an untrusted answer: only a known mode and
 * tone, and only Lodge's own token names with short string values that load
 * nothing (no `url()`, images or escapes). `null` when it names no mode.
 */
export function parsePublishedAppTheme(raw: unknown): PublishedAppTheme | null {
  if (typeof raw !== "object" || raw === null) return null;
  const { mode, tone, tokens, default_appearance, favicon } = raw as Record<string, unknown>;
  if (mode !== "system" && mode !== "light" && mode !== "dark") return null;
  const accepted: PublishedAppTheme["tokens"] = {};
  if (typeof tokens === "object" && tokens !== null) {
    for (const [name, value] of Object.entries(tokens)) {
      if (
        TOKEN_NAMES.has(name) &&
        typeof value === "string" &&
        value.length <= MAX_THEME_VALUE_CHARS &&
        !FETCHING_VALUE.test(value)
      ) {
        accepted[name as AppThemeTokenName] = value;
      }
    }
  }
  const parsed: PublishedAppTheme = {
    mode,
    tone: tone === "warm" ? "warm" : "neutral",
    tokens: accepted,
  };
  // Only a viewer-chosen theme has a default; older publications have none.
  if (mode === "system" && (default_appearance === "light" || default_appearance === "dark")) {
    parsed.default_appearance = default_appearance;
  }
  const parsedFavicon = parseAppLogo(favicon);
  if (parsedFavicon) parsed.favicon = parsedFavicon;
  return parsed;
}

/** A pinned theme's tokens as inline custom properties for host-rendered UI. */
export function appThemeTokenStyle(
  theme: AppThemeSnapshot | null,
): Record<string, string> | undefined {
  if (!theme) return undefined;
  return { ...theme.tokens };
}

/** The Lodge palette tone in use on this page. */
export function currentAppTone(root?: HTMLElement): AppThemeSnapshot["tone"] {
  const resolvedRoot =
    root ?? (typeof document === "undefined" ? null : document.documentElement);
  return resolvedRoot?.dataset.tone === "warm" ? "warm" : "neutral";
}

export function captureAppTheme(
  mode: "light" | "dark",
  root?: HTMLElement,
): AppThemeSnapshot {
  const resolvedRoot =
    root ?? (typeof document === "undefined" ? null : document.documentElement);
  if (!resolvedRoot || typeof getComputedStyle === "undefined") {
    return { mode, tone: "neutral", tokens: {} };
  }
  const computed = getComputedStyle(resolvedRoot);
  const tokens: AppThemeSnapshot["tokens"] = {};
  for (const name of APP_THEME_TOKEN_NAMES) {
    const value = computed.getPropertyValue(name).trim();
    if (value && value.length <= MAX_THEME_VALUE_CHARS) tokens[name] = value;
  }
  return { mode, tone: currentAppTone(resolvedRoot), tokens };
}
