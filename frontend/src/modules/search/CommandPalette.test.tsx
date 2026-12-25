// @vitest-environment jsdom
import { act } from "react";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { expect, it, vi } from "vitest";

import { click, mount, query, type } from "@/components/ui/__tests__/mount";

vi.mock("./paletteSearch", () => ({
  searchPaletteAssets: vi.fn(async () => ({ hits: [], nameSearch: false })),
}));
vi.mock("@/modules/workspace/useOpenAsset", () => ({
  useOpenAsset: () => ({ openAsset: vi.fn() }),
}));
import { CommandPalette } from "./CommandPalette";

const PROJECT = "aaaaaaaa-0000-4000-8000-000000000004";
const SEARCH_ALL = "Search all projects →";

function Here() {
  const location = useLocation();
  return <output>{location.pathname + location.search}</output>;
}

async function openPaletteAt(path: string) {
  const { host } = await mount(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route
          path="*"
          element={
            <>
              <Here />
              <CommandPalette open onOpenChange={() => {}} />
            </>
          }
        />
      </Routes>
    </MemoryRouter>,
  );
  // The palette focuses its input after the dialog opens.
  await act(async () => new Promise((resolve) => setTimeout(resolve, 20)));
  await type(query<HTMLInputElement>(document.body, '[role="dialog"] input'), "battery");
  return host;
}

function button(label: string) {
  return [...document.body.querySelectorAll("button")].find((element) => element.textContent === label) ?? null;
}

it("links from a project's search to the search page across every project", async () => {
  const host = await openPaletteAt(`/projects/${PROJECT}/workspace`);
  await click(button(SEARCH_ALL)!);
  expect(query(host, "output").textContent).toBe("/search?q=battery");
});

it("keeps See all results within the project", async () => {
  const host = await openPaletteAt(`/projects/${PROJECT}/workspace`);
  await click(button("See all results →")!);
  expect(query(host, "output").textContent).toBe(`/projects/${PROJECT}/workspace?q=battery`);
});

it("has no separate link outside a project, where search already covers every project", async () => {
  await openPaletteAt("/admin");
  expect(button("See all results →")).not.toBeNull();
  expect(button(SEARCH_ALL)).toBeNull();
});
