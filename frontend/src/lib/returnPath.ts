/**
 * Where sign-in sends a person back to, when the address names it (`?next=`).
 *
 * The value arrives in a URL anyone can craft, so it is accepted only as a path
 * on this same origin: one leading `/`, never `//` or `/\` (which browsers
 * treat as another host), no backslash anywhere and no control character
 * (browsers drop tabs and newlines, turning `/\t/evil` into `//evil`).
 */

const PUBLIC_CAPABILITY_PATH = /^\/(?:(?:embed|share|a)\/[^/]+|apps)\/?$/;
/** A connector sign-in Lodge starts on the server before leaving for the provider. */
const CONNECTOR_AUTHORIZE_PATH = /^\/api\/connectors\/oauth\/[^/]+\/authorize\/?$/;

export function safeReturnPath(
  value: string | null | undefined,
): string | null {
  if (!value || value.length > 2048) return null;
  if (!value.startsWith("/") || value.startsWith("//")) return null;
  if (value.includes("\\")) return null;
  for (let index = 0; index < value.length; index += 1) {
    const code = value.charCodeAt(index);
    if (code < 0x20 || code === 0x7f) return null;
  }
  return value;
}

/**
 * Pages served outside the signed-in app (hosted apps, embeds, shares, the
 * Apps page) are a separate page load, not a route of this one. So is a
 * connector sign-in: the server answers it by sending the browser on to the
 * provider, which a route of this app cannot do.
 */
export function needsFullPageLoad(path: string): boolean {
  const bare = path.split(/[?#]/, 1)[0];
  return PUBLIC_CAPABILITY_PATH.test(bare) || CONNECTOR_AUTHORIZE_PATH.test(bare);
}
