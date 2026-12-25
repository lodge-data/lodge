import { matchPath } from "react-router-dom";
import { assetPageRoutes, type AssetPageTab } from "./assetPageRoutes";

export function assetPageTab(
  href: string,
  projectId: string,
): AssetPageTab | null {
  let url: URL;
  try {
    url = new URL(href, window.location.origin);
  } catch {
    return null;
  }
  if (url.origin !== window.location.origin) return null;
  const route = assetPageRoutes.find((route) => {
    const match = matchPath(route.path, url.pathname);
    return match?.params.projectId === projectId;
  });
  if (!route) return null;
  const key = url.pathname.endsWith("/network")
    ? url.pathname + url.search
    : url.pathname;
  return {
    tabId: `page:${key}`,
    href: url.pathname + url.search + url.hash,
    label: route.label,
  };
}
/** Library copies have independent identities even when their locations match. */
export function isLibraryPage(page: AssetPageTab, projectId: string): boolean {
  return (
    new URL(page.href, window.location.origin).pathname ===
    `/projects/${projectId}/workspace`
  );
}

export function newLibraryPage(page: AssetPageTab): AssetPageTab {
  return { ...page, tabId: `library:${crypto.randomUUID()}` };
}

/** ``page`` in the slot of ``sourceTabId``, keeping its title until the page
 *  sets its own; the source just closes when ``page`` is already open. */
export function replaceAssetPage(
  pages: AssetPageTab[],
  sourceTabId: string,
  page: AssetPageTab,
): AssetPageTab[] {
  return pages.some((other) => other.tabId === page.tabId)
    ? pages.filter((other) => other.tabId !== sourceTabId)
    : pages.map((other) =>
        other.tabId === sourceTabId ? { ...page, label: other.label } : other,
      );
}
export function readAssetPages(key: string, projectId: string): AssetPageTab[] {
  try {
    const stored: unknown = JSON.parse(sessionStorage.getItem(key) ?? "[]");
    if (!Array.isArray(stored)) return [];
    const pages: AssetPageTab[] = [];
    for (const entry of stored) {
      if (!entry || typeof entry.href !== "string") continue;
      const page = assetPageTab(entry.href, projectId);
      if (!page) continue;
      const tabId =
        isLibraryPage(page, projectId) &&
        typeof entry.tabId === "string" &&
        /^library:[0-9a-f-]{36}$/i.test(entry.tabId)
          ? entry.tabId
          : page.tabId;
      if (pages.some((other) => other.tabId === tabId)) continue;
      pages.push({
        ...page,
        tabId,
        label: typeof entry.label === "string" ? entry.label : page.label,
      });
    }
    return pages;
  } catch (error) {
    console.warn("Could not restore asset tabs", error);
    return [];
  }
}

/** Which page tab was selected when the tab set was last used, read next to
 *  ``readAssetPages``. ``null`` means a workspace tab was selected, so the
 *  conversation's server-side active tab wins; ``undefined`` means nothing was
 *  recorded for this scope. */
export function readActiveAssetPage(key: string): string | null | undefined {
  try {
    const raw = sessionStorage.getItem(`${key}.active`);
    if (raw === null) return undefined;
    const stored: unknown = JSON.parse(raw);
    if (stored && typeof stored === "object" && "tabId" in stored) {
      const { tabId } = stored;
      if (tabId === null || typeof tabId === "string") return tabId;
    }
    return undefined;
  } catch (error) {
    console.warn("Could not restore the selected tab", error);
    return undefined;
  }
}

export function writeActiveAssetPage(key: string, tabId: string | null): void {
  try {
    sessionStorage.setItem(`${key}.active`, JSON.stringify({ tabId }));
  } catch (error) {
    console.warn("Could not persist the selected tab", error);
  }
}

export function pageRequestUrl(requestedPage: string): URL | null {
  if (!requestedPage) return null;
  try {
    return new URL(requestedPage, window.location.origin);
  } catch {
    return null;
  }
}
