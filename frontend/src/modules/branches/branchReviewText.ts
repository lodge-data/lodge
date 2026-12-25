import type { BranchChangeMerge, ProjectBranchRun } from "./api";

export function readableKind(value: string) {
  return value
    .replaceAll("_", " ")
    .replace(/\b\w/g, (letter) => letter.toUpperCase());
}

const HEX_HASH_RE = /^[0-9a-f]{32,}$/i;

const INTERNAL_DETAIL_KEYS = new Set([
  "base_snapshot",
  "base_fingerprint",
  "row_fingerprint",
  "source_asset_id",
  "source_asset_kind",
  "from_entity_id",
  "to_entity_id",
]);

const LIFECYCLE_LABELS: Record<string, string> = {
  archive: "Archived on this branch",
  restore: "Restored on this branch",
  delete: "Deleted on this branch",
};

const HUMANIZED_VALUE_KEYS = new Set([
  "entity_type",
  "relationship_type",
  "from_entity_type",
  "to_entity_type",
]);

const FACT_LABELS: Record<string, string> = {
  entity_type: "Record type",
  relationship_type: "Link type",
  from_entity_type: "From type",
  to_entity_type: "To type",
  lifecycle_action: "Status",
};

export function readableChangeName(resourceKind: string, displayName: string) {
  if (
    resourceKind === "network_graph_projection" &&
    HEX_HASH_RE.test(displayName.trim())
  ) {
    return "Network graph cache";
  }
  return displayName;
}

export function readableDetailValue(value: unknown): string {
  if (Array.isArray(value)) {
    return value.length ? value.map(readableDetailValue).join(", ") : "None";
  }
  if (typeof value === "object" && value !== null) {
    const entries = Object.entries(value);
    return entries.length
      ? entries
          .map(
            ([key, nested]) =>
              `${readableKind(key)}: ${readableDetailValue(nested)}`,
          )
          .join(" · ")
      : "None";
  }
  if (typeof value === "boolean") return value ? "Yes" : "No";
  return String(value);
}

export function visibleChangeFacts(
  details: Record<string, unknown> | null | undefined,
): Array<{ key: string; label: string; value: string }> {
  if (!details) return [];
  const rows: Array<{ key: string; label: string; value: string }> = [];
  for (const [key, raw] of Object.entries(details)) {
    if (raw === null || raw === undefined || raw === "") continue;
    if (INTERNAL_DETAIL_KEYS.has(key)) continue;
    if (key === "source" && raw === "branch_write_guard") continue;
    const label = FACT_LABELS[key] ?? readableKind(key);
    let value: string;
    if (key === "lifecycle_action" && typeof raw === "string") {
      value = LIFECYCLE_LABELS[raw] ?? readableKind(raw);
    } else if (HUMANIZED_VALUE_KEYS.has(key) && typeof raw === "string") {
      value = readableKind(raw);
    } else {
      value = readableDetailValue(raw);
    }
    rows.push({ key, label, value });
  }
  return rows;
}

type Translate = (
  text: string,
  values?: Record<string, string | number>,
) => string;

/** The Check & merge or Delete confirmation, naming what a merge leaves out or overlaps. */
export function runConfirmation(
  t: Translate,
  action: "merge" | "delete",
  leaveOut: number,
  overlapCount = 0,
) {
  if (action === "delete") {
    return {
      title: t("Delete branch"),
      description: t(
        "Move this branch to Deleted branches? Its data is preserved and can be restored.",
      ),
      confirmLabel: t("Delete branch"),
      variant: "destructive" as const,
    };
  }
  if (!leaveOut && overlapCount > 0) {
    return {
      title: t("Merge with overlapping types"),
      description: t(
        "This branch introduces {value0} relationship or operation overlap(s) with Main. Cancel to reconcile on the branch first, or merge anyway and keep both definitions.",
        { value0: overlapCount },
      ),
      confirmLabel: t("Merge anyway"),
      variant: "destructive" as const,
    };
  }
  return {
    title: leaveOut
      ? t("Merge without uncommitted changes")
      : t("Check & merge"),
    description: leaveOut
      ? t(
          "{value0} changes on this branch are not committed and will not be merged. Merge the latest commit anyway? They stay on this branch and can be recovered later.",
          { value0: leaveOut },
        )
      : t(
          "Check and merge this branch's latest commit into Main? The source branch is retained for inspection.",
        ),
    confirmLabel: leaveOut ? t("Merge commit only") : t("Check & merge"),
    variant: leaveOut ? ("destructive" as const) : ("default" as const),
  };
}

/** Opens a survivor's own change on the branch, by its change id and name. */
export type ShowSurvivor = (changeId: string, name: string) => void;

/** One line saying what identity resolution did to a changed record, or null. */
export function mergeSummary(
  t: Translate,
  merge: BranchChangeMerge | null | undefined,
): string | null {
  if (!merge) return null;
  if (merge.merged_into) {
    return t("Merged into {value0}", {
      value0: merge.merged_into.display_name,
    });
  }
  if (merge.merged_into_hidden) {
    return t("Merged into a record you cannot open");
  }
  if (merge.absorbed_count === 1) return t("Absorbed 1 record");
  if (merge.absorbed_count > 1) {
    return t("Absorbed {value0} records", { value0: merge.absorbed_count });
  }
  return null;
}

/** Whether identity resolution merged this record away into another. */
export function isMergedAway(
  merge: BranchChangeMerge | null | undefined,
): boolean {
  return Boolean(merge?.merged_into || merge?.merged_into_hidden);
}

/** The checks a branch run's report marks failed, whichever shape it carries. */
export function failedRunChecks(
  run: ProjectBranchRun,
): Record<string, unknown>[] {
  const reportChecks = run.report.checks;
  const checks: unknown[] = Array.isArray(reportChecks)
    ? reportChecks
    : reportChecks &&
        typeof reportChecks === "object" &&
        "checks" in reportChecks &&
        Array.isArray(reportChecks.checks)
      ? reportChecks.checks
      : [];
  return checks.filter(
    (check): check is Record<string, unknown> =>
      typeof check === "object" &&
      check !== null &&
      "status" in check &&
      check.status === "failed",
  );
}
