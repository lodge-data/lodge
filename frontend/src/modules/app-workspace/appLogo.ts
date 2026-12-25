/**
 * A hosted app's sign-in logo: one small inline image, cleaned by the server,
 * that loads nothing. The limits here mirror the server's
 * (`backend/modules/public_apps/logo.py`), so a file that would be refused is
 * refused before it is sent.
 */

/** The most a logo may weigh, decoded. */
export const MAX_LOGO_BYTES = 64 * 1024;
/** The image types a publisher may choose. */
export const LOGO_TYPES = ["image/svg+xml", "image/png", "image/jpeg", "image/webp"] as const;

const LOGO_DATA_URL = new RegExp(
  `^data:(?:${LOGO_TYPES.map((type) => type.replace("+", "\\+")).join("|")});base64,[A-Za-z0-9+/]+={0,2}$`,
);
/** The longest stored logo: its type prefix plus base64 of the largest image. */
const MAX_LOGO_CHARS = "data:image/svg+xml;base64,".length + Math.ceil(MAX_LOGO_BYTES / 3) * 4;

/** A logo from an untrusted answer, or undefined when it is not a safe inline image. */
export function parseAppLogo(raw: unknown): string | undefined {
  return typeof raw === "string" && raw.length <= MAX_LOGO_CHARS && LOGO_DATA_URL.test(raw)
    ? raw
    : undefined;
}

// The server writes every attribute double-quoted, so this reads all its paint.
const SVG_PAINT = /\b(?:fill|stroke|stop-color|color)="([^"]*)"/g;
const TEXT_COLORED_PAINT = new Set([
  "currentcolor",
  "none",
  "inherit",
  "transparent",
  "black",
  "#000",
  "#000000",
]);

/**
 * Whether a logo is a single-color SVG drawn in black (SVG's default paint) or
 * the text color. Such a logo is drawn in the page's text color so it reads in
 * light and dark alike; a colored logo keeps its own colors.
 */
export function logoFollowsText(logo: string): boolean {
  const prefix = "data:image/svg+xml;base64,";
  if (!logo.startsWith(prefix)) return false;
  let svg: string;
  try {
    svg = atob(logo.slice(prefix.length));
  } catch {
    return false;
  }
  for (const [, value] of svg.matchAll(SVG_PAINT)) {
    if (!TEXT_COLORED_PAINT.has(value.trim().toLowerCase())) return false;
  }
  return true;
}
