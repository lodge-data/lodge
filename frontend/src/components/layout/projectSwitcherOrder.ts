/** Ordering and recents for the project switcher. */

// Recently opened projects, newest first, per browser. A convenience only:
// storage can be unavailable (private windows), so every access is guarded.
const RECENT_PROJECTS_KEY = "lodge:recent-projects";
const RECENT_LIMIT = 5;
// Below this a plain list is quicker to scan than a search box.
export const SEARCH_THRESHOLD = 8;

export function readRecentProjectIds(): string[] {
  try {
    const raw = JSON.parse(localStorage.getItem(RECENT_PROJECTS_KEY) ?? "[]");
    return Array.isArray(raw)
      ? raw.filter((id): id is string => typeof id === "string")
      : [];
  } catch {
    return [];
  }
}

export function rememberRecentProject(id: string): void {
  try {
    const next = [
      id,
      ...readRecentProjectIds().filter((other) => other !== id),
    ].slice(0, 20);
    localStorage.setItem(RECENT_PROJECTS_KEY, JSON.stringify(next));
  } catch {
    // Recents are optional.
  }
}

/**
 * The switcher's two sections. A query filters every project by name; with
 * no query and recents enabled, the active and recently opened projects come
 * first (up to RECENT_LIMIT) and the rest follow A-Z.
 */
export function arrangeProjects<P extends { id: string; name: string }>(
  projects: P[],
  options: {
    query: string;
    recentIds: string[];
    activeId?: string;
    showRecent: boolean;
  },
): { recent: P[]; rest: P[] } {
  const byName = [...projects].sort((a, b) =>
    a.name.localeCompare(b.name, undefined, { sensitivity: "base" }),
  );
  const needle = options.query.trim().toLowerCase();
  if (needle) {
    return {
      recent: [],
      rest: byName.filter((project) =>
        project.name.toLowerCase().includes(needle),
      ),
    };
  }
  if (!options.showRecent) return { recent: [], rest: byName };
  const byId = new Map(projects.map((project) => [project.id, project]));
  const recent = [
    ...(options.activeId ? [options.activeId] : []),
    ...options.recentIds,
  ]
    .filter((id, index, ids) => ids.indexOf(id) === index)
    .map((id) => byId.get(id))
    .filter((project): project is P => Boolean(project))
    .slice(0, RECENT_LIMIT);
  const recentSet = new Set(recent.map((project) => project.id));
  return {
    recent,
    rest: byName.filter((project) => !recentSet.has(project.id)),
  };
}
