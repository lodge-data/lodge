import type { EditSessionRead } from "./api";

export function buildCollaboraIframeSrc(
  session: EditSessionRead,
  locale: string,
): string {
  const params = new URLSearchParams({
    WOPISrc: session.wopi_src,
    access_token: session.access_token,
    access_token_ttl: String(session.access_token_ttl),
    lang: locale,
  });
  const joiner = session.cool_url.includes("?") ? "&" : "?";
  return `${session.cool_url}${joiner}${params.toString()}`;
}
