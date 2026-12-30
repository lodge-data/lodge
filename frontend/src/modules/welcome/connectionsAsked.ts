const LINK = /\/connections\?type=([a-z0-9_]+)/g;

const readable = (text: string) =>
  text.replace(/%2F/gi, "/").replace(/%3F/gi, "?").replace(/%3D/gi, "=");

/** The systems the AI asks the person to connect, from the links in its reply. */
export function connectionsAsked(said: string): string[] {
  return [...new Set([...readable(said).matchAll(LINK)].map((match) => match[1]))];
}
