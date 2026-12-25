// @vitest-environment jsdom
import { describe, expect, it } from "vitest";
import {
  assetPageTab,
  readAssetPages,
  replaceAssetPage,
} from "./assetPagePaths";
import { workspaceLink } from "./workspaceLink";
it("only admits same-project asset pages, preserving query and locator", () => {
  expect(
    assetPageTab("/projects/p/documents/a?view=detail#page=2", "p")?.href,
  ).toBe("/projects/p/documents/a?view=detail#page=2");
  for (const path of [
    "https://other.example/projects/p/workspace",
    "/projects/other/workspace",
    "/projects/p/home",
    "/admin",
    "javascript:alert(1)",
    "http://[",
  ])
    expect(assetPageTab(path, "p")).toBeNull();
});
it("admits project destinations as tabs only inside the current project", () => {
  for (const path of [
    "store",
    "start",
    "setup",
    "connections",
    "branches",
    "members",
    "app-access",
  ]) {
    expect(assetPageTab(`/projects/p/${path}`, "p")?.href).toBe(
      `/projects/p/${path}`,
    );
    expect(assetPageTab(`/projects/other/${path}`, "p")).toBeNull();
  }
});
it("restores valid tabs once and rejects corrupt or cross-project stored paths", () => {
  sessionStorage.setItem(
    "tabs",
    JSON.stringify([
      { href: "/projects/p/files/a", label: "A" },
      { href: "/projects/p/files/a" },
      { href: "/projects/other/files/a" },
      { href: "http://[" },
    ]),
  );
  expect(readAssetPages("tabs", "p")).toEqual([
    {
      tabId: "page:/projects/p/files/a",
      href: "/projects/p/files/a",
      label: "A",
    },
  ]);
});
it("resolves editor links into the shared tabset only within the project", () => {
  expect(
    workspaceLink(
      new URL(
        "/projects/p/workspaces/spreadsheet/a/standalone",
        location.origin,
      ),
      "p",
    ),
  ).toEqual({ kind: "spreadsheet", id: "a" });
  expect(
    workspaceLink(
      new URL(
        "/projects/p/research?workspace_kind=transform&workspace_id=a",
        location.origin,
      ),
      "p",
    ),
  ).toMatchObject({ kind: "transform", id: "a" });
  expect(
    workspaceLink(
      new URL("/projects/other/transforms/a/edit", location.origin),
      "p",
    ),
  ).toBeNull();
});

describe("replaceAssetPage", () => {
  const page = (id: string, label = `Info ${id}`) => ({
    tabId: `page:/projects/p/entities/${id}`,
    href: `/projects/p/entities/${id}`,
    label,
  });

  it("puts the branch copy in the source's slot with the source's title", () => {
    const pages = [page("a"), page("main", "Robinson"), page("b")];
    expect(
      replaceAssetPage(pages, page("main").tabId, page("copy", "Entity")),
    ).toEqual([page("a"), page("copy", "Robinson"), page("b")]);
  });

  it("closes the source when the target is already open", () => {
    const pages = [page("main"), page("copy")];
    expect(replaceAssetPage(pages, page("main").tabId, page("copy"))).toEqual([
      page("copy"),
    ]);
  });
});

it("labels the App store and the first-run view as their own tabs", () => {
  expect(assetPageTab("/projects/p/store", "p")?.label).toBe("App store");
  expect(assetPageTab("/projects/p/start", "p")?.label).toBe(
    "Start from an app",
  );
  expect(assetPageTab("/projects/p/start", "p")?.tabId).not.toBe(
    assetPageTab("/projects/p/store", "p")?.tabId,
  );
});
