import { expect, it } from "vitest";
import type { AssetPageTab } from "./assetPageRoutes";
import {
  restoreTabSelection,
  type TabSelectionInputs,
} from "./restoreTabSelection";

const page = (name: string): AssetPageTab => ({
  tabId: `page:/projects/p/${name}`,
  href: `/projects/p/${name}`,
  label: name,
});
const library = page("workspace");
const connections = page("connections");
const inputs = (
  overrides: Partial<TabSelectionInputs>,
): TabSelectionInputs => ({
  stored: [],
  storedActive: undefined,
  requested: null,
  library,
  hasWorkspaceTabs: false,
  libraryRequested: false,
  openingWorkspace: false,
  fallbackToLibrary: false,
  ...overrides,
});

it("restores a saved page selection over the server's active workspace", () => {
  expect(
    restoreTabSelection(
      inputs({
        stored: [library],
        storedActive: library.tabId,
        hasWorkspaceTabs: true,
      }),
    ),
  ).toEqual({ pages: [library], activePageId: library.tabId });
});
it("restores a saved workspace selection to the server's active workspace", () => {
  expect(
    restoreTabSelection(
      inputs({ stored: [library], storedActive: null, hasWorkspaceTabs: true }),
    ).activePageId,
  ).toBeNull();
});
it("selects a page when a saved workspace selection has no workspace left", () => {
  expect(
    restoreTabSelection(inputs({ stored: [library], storedActive: null }))
      .activePageId,
  ).toBe(library.tabId);
});
it("ignores a saved selection whose page is no longer open", () => {
  expect(
    restoreTabSelection(
      inputs({
        stored: [library],
        storedActive: connections.tabId,
        hasWorkspaceTabs: true,
      }),
    ).activePageId,
  ).toBeNull();
});
it("lets an explicit request win over the saved selection", () => {
  const saved = {
    stored: [library],
    storedActive: null,
    hasWorkspaceTabs: true,
  };
  expect(
    restoreTabSelection(inputs({ ...saved, requested: connections })),
  ).toEqual({ pages: [library, connections], activePageId: connections.tabId });
  expect(
    restoreTabSelection(
      inputs({ ...saved, storedActive: library.tabId, openingWorkspace: true }),
    ).activePageId,
  ).toBeNull();
  expect(
    restoreTabSelection(
      inputs({ stored: [connections], libraryRequested: true }),
    ),
  ).toEqual({ pages: [connections, library], activePageId: library.tabId });
});
it("opens the Library when nothing is restorable and the workbench asks for it", () => {
  expect(restoreTabSelection(inputs({ fallbackToLibrary: true }))).toEqual({
    pages: [library],
    activePageId: library.tabId,
  });
  expect(restoreTabSelection(inputs({}))).toEqual({
    pages: [],
    activePageId: null,
  });
});
