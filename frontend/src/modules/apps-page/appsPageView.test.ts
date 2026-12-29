import { describe, expect, it } from "vitest";
import type { AppsPageApp } from "./appsPageData";
import {
  filterApps,
  groupApps,
  NO_FILTER,
  projectChoices,
  readFilter,
  readPreferences,
  savePreferences,
  sortApps,
  writeFilter,
} from "./appsPageView";

function app(name: string, more: Partial<AppsPageApp> = {}): AppsPageApp {
  return {
    key: name,
    id: name,
    name,
    description: null,
    logo: null,
    place: null,
    projectId: null,
    organization: null,
    updatedAt: null,
    published: null,
    starred: false,
    href: "/a/x",
    thumbnail: null,
    guest: null,
    ...more,
  };
}

const names = (apps: AppsPageApp[]) => apps.map((entry) => entry.name);

const APPS = [
  app("Line map", { organization: "Alder", projectId: "p1", place: "Dispatch", published: true }),
  app("Crew", {
    organization: "Alder",
    projectId: "p1",
    place: "Dispatch",
    description: "The schedule, by train",
    published: false,
  }),
  app("Café schedule", { organization: "Bistro", projectId: "p2", place: "Dispatch" }),
];

describe("filterApps", () => {
  it("finds every word anywhere, whatever the case and accents", () => {
    expect(names(filterApps(APPS, { ...NO_FILTER, query: "SCHEDULE cafe" }))).toEqual([
      "Café schedule",
    ]);
    expect(names(filterApps(APPS, { ...NO_FILTER, query: "alder" }))).toEqual([
      "Line map",
      "Crew",
    ]);
  });

  it("tells projects of the same name apart, and leaves out apps of unknown status", () => {
    expect(names(filterApps(APPS, { ...NO_FILTER, project: "p2" }))).toEqual(["Café schedule"]);
    expect(names(filterApps(APPS, { ...NO_FILTER, status: "unpublished" }))).toEqual(["Crew"]);
    expect(projectChoices(APPS, "Alder")).toEqual([{ value: "p1", name: "Dispatch", count: 2 }]);
  });
});

describe("sortApps", () => {
  it("puts apps named for the search before those that mention it", () => {
    expect(names(sortApps([APPS[1], APPS[2]], "name", "schedule"))).toEqual([
      "Café schedule",
      "Crew",
    ]);
  });

  it("orders by the latest change, apps without one last", () => {
    const old = app("Old", { updatedAt: "2026-01-01T00:00:00Z" });
    const recent = app("Recent", { updatedAt: "2026-02-01T00:00:00Z" });
    expect(names(sortApps([app("Unknown"), old, recent], "updated"))).toEqual([
      "Recent",
      "Old",
      "Unknown",
    ]);
  });
});

describe("groupApps", () => {
  it("lists starred apps first and once, and unnamed groups last", () => {
    const groups = groupApps(
      [app("Loose"), ...APPS, app("Pick", { organization: "Alder", starred: true })],
      "organization",
    );
    expect(groups.map((group) => [group.kind, group.name, names(group.apps)])).toEqual([
      ["starred", null, ["Pick"]],
      ["organization", "Alder", ["Line map", "Crew"]],
      ["organization", "Bistro", ["Café schedule"]],
      ["organization", null, ["Loose"]],
    ]);
  });
});

describe("the address and the kept view", () => {
  it("round-trips the filters and keeps the sign-in organization", () => {
    const filter = { query: "a b", organization: "Alder & Co", project: "p1", status: "published" } as const;
    const written = writeFilter("?org=alder", filter);
    expect(new URLSearchParams(written).get("org")).toBe("alder");
    expect(readFilter(written)).toEqual(filter);
    expect(writeFilter(written, NO_FILTER)).toBe("?org=alder");
  });

  it("falls back to the default view when the browser keeps nothing or nonsense", () => {
    const standard = { grouping: null, order: "name", layout: "grid" };
    expect(readPreferences(() => ({ getItem: () => "{" }))).toEqual(standard);
    expect(
      readPreferences(() => {
        throw new Error("blocked");
      }),
    ).toEqual(standard);
    let kept: string | null = null;
    const chosen = { grouping: "project", order: "updated", layout: "list" } as const;
    savePreferences(() => ({ setItem: (_key, value) => (kept = value) }), chosen);
    expect(readPreferences(() => ({ getItem: () => kept }))).toEqual(chosen);
  });
});
