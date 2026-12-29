/**
 * What the Apps page shows of a person's apps: the search and filters, the
 * order, and the groups.
 *
 * The search and filters live in the address, so coming back from an app
 * returns to the same list. How the list is laid out (grouping, order, grid or
 * list) is a preference this browser keeps.
 */

import type { AppsPageApp } from "./appsPageData";

export type AppsStatus = "published" | "unpublished";
export type AppsGrouping = "none" | "organization" | "project";
export type AppsOrder = "name" | "updated";
export type AppsLayout = "grid" | "list";

export interface AppsFilter {
  query: string;
  organization: string | null;
  /** A project's id. */
  project: string | null;
  status: AppsStatus | null;
}

export interface AppsPreferences {
  /** `null` until chosen: apps of several organizations are then grouped by it. */
  grouping: AppsGrouping | null;
  order: AppsOrder;
  layout: AppsLayout;
}

export interface AppsGroup {
  key: string;
  kind: "starred" | "organization" | "project" | "rest";
  /** The organization's or project's name; `null` for the others and for unnamed ones. */
  name: string | null;
  apps: AppsPageApp[];
}

export interface AppsChoice {
  value: string;
  name: string;
  count: number;
}

export const NO_FILTER: AppsFilter = {
  query: "",
  organization: null,
  project: null,
  status: null,
};

const DEFAULT_PREFERENCES: AppsPreferences = { grouping: null, order: "name", layout: "grid" };
const PREFERENCES_KEY = "lodge.apps-page.view";

/** Case and accents do not matter to a search. */
function folded(value: string): string {
  return value.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase();
}

function byName(a: string, b: string): number {
  return a.localeCompare(b, undefined, { sensitivity: "base", numeric: true });
}

/** Every word of the search appears somewhere in the app's name, description or place. */
function matchesQuery(app: AppsPageApp, words: string[]): boolean {
  if (words.length === 0) return true;
  const text = folded(
    [app.name, app.description, app.place, app.organization].filter(Boolean).join("\n"),
  );
  return words.every((word) => text.includes(word));
}

export function filterApps(apps: AppsPageApp[], filter: AppsFilter): AppsPageApp[] {
  const words = folded(filter.query).split(/\s+/).filter(Boolean);
  return apps.filter(
    (app) =>
      (filter.organization === null || app.organization === filter.organization) &&
      (filter.project === null || app.projectId === filter.project) &&
      (filter.status === null || app.published === (filter.status === "published")) &&
      matchesQuery(app, words),
  );
}

export function sortApps(apps: AppsPageApp[], order: AppsOrder, query = ""): AppsPageApp[] {
  const words = folded(query).split(/\s+/).filter(Boolean);
  // While searching, apps named for the search come before those that only mention it.
  const named = (app: AppsPageApp) =>
    words.length > 0 && words.every((word) => folded(app.name).includes(word)) ? 0 : 1;
  return [...apps].sort(
    (a, b) =>
      named(a) - named(b) ||
      (order === "updated"
        ? (Date.parse(b.updatedAt ?? "") || 0) - (Date.parse(a.updatedAt ?? "") || 0)
        : 0) ||
      byName(a.name, b.name) ||
      a.key.localeCompare(b.key),
  );
}

/** Starred apps first, then the rest by the grouping; each app appears once. */
export function groupApps(apps: AppsPageApp[], grouping: AppsGrouping): AppsGroup[] {
  const starred = apps.filter((app) => app.starred);
  const rest = apps.filter((app) => !app.starred);
  const groups = new Map<string, AppsGroup>();
  for (const app of rest) {
    const [id, name] =
      grouping === "organization"
        ? [app.organization, app.organization]
        : grouping === "project"
          ? [app.projectId, app.place]
          : [null, null];
    const key = `${grouping}:${id ?? ""}`;
    const group = groups.get(key) ?? {
      key,
      kind: grouping === "none" ? "rest" : grouping,
      name,
      apps: [],
    };
    group.apps.push(app);
    groups.set(key, group);
  }
  // Apps with no organization or project of their own come last.
  const ordered = [...groups.values()].sort(
    (a, b) =>
      Number(a.name === null) - Number(b.name === null) || byName(a.name ?? "", b.name ?? ""),
  );
  return [
    ...(starred.length > 0
      ? [{ key: "starred", kind: "starred" as const, name: null, apps: starred }]
      : []),
    ...ordered,
  ];
}

function choices(
  apps: AppsPageApp[],
  read: (app: AppsPageApp) => [value: string | null, name: string | null],
): AppsChoice[] {
  const found = new Map<string, AppsChoice>();
  for (const app of apps) {
    const [value, name] = read(app);
    if (value === null || name === null) continue;
    const known = found.get(value);
    if (known) known.count += 1;
    else found.set(value, { value, name, count: 1 });
  }
  return [...found.values()].sort((a, b) => byName(a.name, b.name));
}

export function organizationChoices(apps: AppsPageApp[]): AppsChoice[] {
  return choices(apps, (app) => [app.organization, app.organization]);
}

/** The projects to choose from: those of the chosen organization, when there is one. */
export function projectChoices(apps: AppsPageApp[], organization: string | null): AppsChoice[] {
  return choices(
    organization === null ? apps : apps.filter((app) => app.organization === organization),
    (app) => [app.projectId, app.place],
  );
}

export function isFiltering(filter: AppsFilter): boolean {
  return (
    filter.query.trim() !== "" ||
    filter.organization !== null ||
    filter.project !== null ||
    filter.status !== null
  );
}

/** The address's names for the filters. `org` is taken: it names whose sign-in to show. */
const PARAMS = { query: "q", organization: "in", project: "project", status: "status" } as const;

export function readFilter(search: string): AppsFilter {
  const params = new URLSearchParams(search);
  const status = params.get(PARAMS.status);
  return {
    query: params.get(PARAMS.query) ?? "",
    organization: params.get(PARAMS.organization) || null,
    project: params.get(PARAMS.project) || null,
    status: status === "published" || status === "unpublished" ? status : null,
  };
}

/** The address's search part with the filters in it, its other parameters kept. */
export function writeFilter(search: string, filter: AppsFilter): string {
  const params = new URLSearchParams(search);
  for (const [name, param] of Object.entries(PARAMS)) {
    const value = filter[name as keyof AppsFilter];
    if (value) params.set(param, value);
    else params.delete(param);
  }
  const written = params.toString();
  return written ? `?${written}` : "";
}

export function readPreferences(keep: () => Pick<Storage, "getItem">): AppsPreferences {
  try {
    const kept = JSON.parse(keep().getItem(PREFERENCES_KEY) ?? "{}") as Record<string, unknown>;
    return {
      grouping:
        kept.grouping === "none" || kept.grouping === "organization" || kept.grouping === "project"
          ? kept.grouping
          : DEFAULT_PREFERENCES.grouping,
      order: kept.order === "updated" ? "updated" : DEFAULT_PREFERENCES.order,
      layout: kept.layout === "list" ? "list" : DEFAULT_PREFERENCES.layout,
    };
  } catch {
    return DEFAULT_PREFERENCES;
  }
}

export function savePreferences(
  keep: () => Pick<Storage, "setItem">,
  preferences: AppsPreferences,
): void {
  try {
    keep().setItem(PREFERENCES_KEY, JSON.stringify(preferences));
  } catch {
    // A browser that keeps nothing still shows the chosen view until it is closed.
  }
}
