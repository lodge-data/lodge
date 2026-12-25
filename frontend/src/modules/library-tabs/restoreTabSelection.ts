import type { AssetPageTab } from "./assetPageRoutes";

export interface TabSelectionInputs {
  /** Page tabs saved for this tab set, in strip order. */
  stored: AssetPageTab[];
  /** The page tab that was selected when the tab set was last used. ``null``
   *  records that a workspace tab was selected; ``undefined`` records nothing. */
  storedActive: string | null | undefined;
  /** A page the URL asks to open now. */
  requested: AssetPageTab | null;
  library: AssetPageTab;
  hasWorkspaceTabs: boolean;
  libraryRequested: boolean;
  openingWorkspace: boolean;
  /** Nothing else is restorable, so the workbench starts on the Library. */
  fallbackToLibrary: boolean;
}

export interface TabSelection {
  pages: AssetPageTab[];
  activePageId: string | null;
}

function withPage(pages: AssetPageTab[], page: AssetPageTab): AssetPageTab[] {
  return pages.some((other) => other.tabId === page.tabId)
    ? pages
    : [...pages, page];
}

/** The page tabs and selection a tab set mounts with, so its first paint is
 *  the restored state rather than a default corrected by later effects.
 *
 *  Precedence: an explicit request in the URL (Library, a page, a workspace
 *  launch), then the selection saved for this tab set, then the default. A
 *  ``null`` active page selects the conversation's active workspace tab. */
export function restoreTabSelection({
  stored,
  storedActive,
  requested,
  library,
  hasWorkspaceTabs,
  libraryRequested,
  openingWorkspace,
  fallbackToLibrary,
}: TabSelectionInputs): TabSelection {
  let pages = stored.length
    ? stored
    : hasWorkspaceTabs ||
        libraryRequested ||
        openingWorkspace ||
        fallbackToLibrary
      ? [library]
      : [];
  if (libraryRequested) {
    const existing = pages.find(
      (page) => page.href.split(/[?#]/)[0] === library.href.split(/[?#]/)[0],
    );
    return existing
      ? { pages, activePageId: existing.tabId }
      : { pages: withPage(pages, library), activePageId: library.tabId };
  }
  if (requested) {
    pages = withPage(pages, requested);
    return { pages, activePageId: requested.tabId };
  }
  if (openingWorkspace) return { pages, activePageId: null };
  if (storedActive === null && hasWorkspaceTabs) {
    return { pages, activePageId: null };
  }
  if (storedActive && pages.some((page) => page.tabId === storedActive)) {
    return { pages, activePageId: storedActive };
  }
  return {
    pages,
    activePageId: hasWorkspaceTabs ? null : (pages[0]?.tabId ?? null),
  };
}
