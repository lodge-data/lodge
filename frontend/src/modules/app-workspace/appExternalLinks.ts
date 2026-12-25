export const APP_EXTERNAL_LINK = "lodge-app-external-link";

/** Runs inside the isolated app; only the host can create a browser tab, so
 * link clicks and window.open both ask it to. */
function installExternalLinks(nonce: string) {
  // Both helpers live inside this function: it is serialized into the frame.
  const webUrl = (raw: string): URL | null => {
    try {
      const url = new URL(raw, window.location.href);
      return ["http:", "https:"].includes(url.protocol) ? url : null;
    } catch {
      return null;
    }
  };
  const askHostToOpen = (url: URL) =>
    window.parent.postMessage(
      { type: "lodge-app-external-link", nonce, href: url.href },
      "*",
    );
  document.addEventListener("click", (event) => {
    if (!event.isTrusted || event.defaultPrevented || event.button !== 0)
      return;
    const anchor = event
      .composedPath()
      .find(
        (node): node is HTMLAnchorElement =>
          node instanceof HTMLAnchorElement && node.hasAttribute("href"),
      );
    if (!anchor || anchor.hasAttribute("download")) return;
    const url = webUrl(anchor.href);
    if (
      !url ||
      (url.origin === window.location.origin && anchor.target !== "_blank")
    )
      return;
    event.preventDefault();
    askHostToOpen(url);
  });
  // The frame cannot open a tab itself, so window.open asks the host the same
  // way a link click does. It returns null, as a blocked or noopener open does.
  // An empty target would resolve to the host page itself, so it opens nothing.
  window.open = (target?: string | URL) => {
    const raw = target === undefined ? "" : String(target).trim();
    const url = raw === "" ? null : webUrl(raw);
    if (url) askHostToOpen(url);
    return null;
  };
}

export function externalLinksBootstrap(nonce: string): string {
  return `;(${installExternalLinks.toString()})(${JSON.stringify(nonce)});\n`;
}

/**
 * A tab the host opens carries the person's Lodge session, so an app may open
 * Lodge pages (a record, a project) but never Lodge's API, where a GET could
 * act as that person.
 */
function isLodgeApiUrl(url: URL): boolean {
  return (
    url.origin === window.location.origin &&
    (url.pathname === "/api" || url.pathname.startsWith("/api/"))
  );
}

/** Called only after the session has checked the sending frame and nonce. */
export function openAppExternalLink(href: unknown): void {
  if (typeof href !== "string" || !navigator.userActivation?.isActive) return;
  let url: URL;
  try {
    url = new URL(href);
  } catch {
    return;
  }
  if (
    !["http:", "https:"].includes(url.protocol) ||
    url.username ||
    url.password ||
    isLodgeApiUrl(url)
  )
    return;
  window.open(url.href, "_blank", "noopener,noreferrer");
}
