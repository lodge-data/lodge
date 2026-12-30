const LINK = /\/connections\?type=([a-z0-9_]+)/g;

const readable = (text: string) =>
  text.replace(/%2F/gi, "/").replace(/%3F/gi, "?").replace(/%3D/gi, "=");

/** The systems the AI asks the person to connect, from the links in its reply,
 * and what is left to say once each link is a card they can press. */
export function connectionsAsked(said: string): { types: string[]; rest: string } {
  const types = [...new Set([...readable(said).matchAll(LINK)].map((match) => match[1]))];
  if (types.length === 0) return { types, rest: said };
  const rest = said
    .split(/\n{2,}/)
    .filter((paragraph) => readable(paragraph).search(LINK) === -1)
    .join("\n\n");
  return { types, rest };
}
