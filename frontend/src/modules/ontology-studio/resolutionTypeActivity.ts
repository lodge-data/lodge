export type ResolutionTypeOption = { name: string; label: string };

/** Per-type review queue and run state, from one grouped stats read. */
export type ResolutionTypeActivity =
  | { status: "loading" }
  | { status: "error"; message: string }
  | {
      status: "ready";
      pendingByType: Record<string, number>;
      activeRunByType: Record<string, string>;
    };

const ANY_TYPE = "*";

export function pendingCount(
  activity: ResolutionTypeActivity,
  name: string,
): number {
  return activity.status === "ready" ? (activity.pendingByType[name] ?? 0) : 0;
}

export function runState(
  activity: ResolutionTypeActivity,
  name: string,
): string | null {
  return activity.status === "ready"
    ? (activity.activeRunByType[name] ?? null)
    : null;
}

/**
 * Types with decisions to review or an unfinished run come first, busiest
 * first; the rest keep their alphabetical order with "Any object type" last.
 */
export function rankResolutionTypes(
  options: ResolutionTypeOption[],
  activity: ResolutionTypeActivity,
): { busy: ResolutionTypeOption[]; rest: ResolutionTypeOption[] } {
  const busy = options
    .filter(
      (option) =>
        pendingCount(activity, option.name) > 0 ||
        runState(activity, option.name) !== null,
    )
    .sort(
      (left, right) =>
        pendingCount(activity, right.name) -
          pendingCount(activity, left.name) ||
        Number(runState(activity, right.name) !== null) -
          Number(runState(activity, left.name) !== null) ||
        left.label.localeCompare(right.label),
    );
  const busyNames = new Set(busy.map((option) => option.name));
  const rest = options
    .filter((option) => !busyNames.has(option.name))
    .sort(
      (left, right) =>
        Number(left.name === ANY_TYPE) - Number(right.name === ANY_TYPE) ||
        left.label.localeCompare(right.label),
    );
  return { busy, rest };
}

/** The default selection: the type with the most decisions waiting. */
export function busiestResolutionType(
  options: ResolutionTypeOption[],
  activity: ResolutionTypeActivity,
): string | null {
  return rankResolutionTypes(options, activity).busy[0]?.name ?? null;
}

/**
 * Types that hold decisions or runs but are missing from the schema list
 * (deprecated since the run) stay reachable, or their queue would be orphaned.
 */
export function withActivityTypes<Option extends ResolutionTypeOption>(
  options: Option[],
  activity: ResolutionTypeActivity,
  missingOption: (name: string) => Option,
): Option[] {
  if (activity.status !== "ready") return options;
  const known = new Set(options.map((option) => option.name));
  const activeNames = new Set([
    ...Object.keys(activity.pendingByType),
    ...Object.keys(activity.activeRunByType),
  ]);
  const extra = [...activeNames].filter((name) => !known.has(name));
  return [...options, ...extra.map(missingOption)];
}
