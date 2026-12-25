import type { ProjectBranch, ProjectBranchTouchedResource } from "./api";

/** Authored ontology kinds surfaced in the Ontology / Data Map in-context pill. */
export const ONTOLOGY_COLLAB_KINDS = [
  "entity_type",
  "relationship_type",
  "ontology_operation",
  "ontology_schema",
  "operational_rule",
  "ontology_workspace",
] as const;

const KIND_BUCKETS: Array<{
  kinds: readonly string[];
  singular: string;
  plural: string;
}> = [
  { kinds: ["app_workspace"], singular: "app", plural: "apps" },
  {
    kinds: [
      "entity_type",
      "relationship_type",
      "ontology_operation",
      "ontology_schema",
      "operational_rule",
      "ontology_workspace",
      "site_model",
    ],
    singular: "ontology",
    plural: "ontology",
  },
  {
    kinds: ["workflow_automation", "function", "transform"],
    singular: "automation",
    plural: "automations",
  },
  {
    kinds: [
      "document_workspace",
      "spreadsheet_workspace",
      "network_workspace",
      "datatable",
      "tabular_ontology_mapping",
      "document",
      "file",
    ],
    singular: "file",
    plural: "files",
  },
  {
    kinds: ["entity", "relationship"],
    singular: "record",
    plural: "records",
  },
];

export function formatRelativeActivity(
  iso: string | null | undefined,
  nowMs: number = Date.now(),
): string {
  if (!iso) return "";
  const ts = Date.parse(iso);
  if (Number.isNaN(ts)) return "";
  const deltaSec = Math.max(0, Math.floor((nowMs - ts) / 1000));
  if (deltaSec < 60) return "just now";
  const mins = Math.floor(deltaSec / 60);
  if (mins < 60) return `${mins}m ago`;
  const hours = Math.floor(mins / 60);
  if (hours < 24) return `${hours}h ago`;
  const days = Math.floor(hours / 24);
  if (days < 30) return `${days}d ago`;
  return `${Math.floor(days / 30)}mo ago`;
}

export function formatChangeSummary(
  counts: Record<string, number> | undefined,
  totalChanges?: number,
): string {
  if (!counts || !Object.keys(counts).length) {
    if (!totalChanges) return "No changes";
    return totalChanges === 1 ? "1 change" : `${totalChanges} changes`;
  }
  const claimed = new Set<string>();
  const parts: string[] = [];
  for (const bucket of KIND_BUCKETS) {
    let sum = 0;
    for (const kind of bucket.kinds) {
      if (counts[kind]) {
        sum += counts[kind];
        claimed.add(kind);
      }
    }
    if (sum > 0) {
      parts.push(`${sum} ${sum === 1 ? bucket.singular : bucket.plural}`);
    }
  }
  let other = 0;
  for (const [kind, count] of Object.entries(counts)) {
    if (!claimed.has(kind) && count > 0) other += count;
  }
  if (other > 0) {
    parts.push(`${other} ${other === 1 ? "other" : "other"}`);
  }
  if (!parts.length) return "No changes";
  return parts.slice(0, 3).join(" · ");
}

export function branchLiveLabel(branch: ProjectBranch): string | null {
  if (branch.active_run_action) {
    const action = branch.active_run_action;
    if (action === "merge") return "Merging";
    if (action === "rebase") return "Rebasing";
    if (action === "delete") return "Deleting";
    return "Running";
  }
  if ((branch.active_agent_count ?? 0) > 0) {
    return "Agent active";
  }
  return null;
}

export interface BranchResourceMatch {
  branch: ProjectBranch;
  matches: ProjectBranchTouchedResource[];
}

export function branchesEditingResource(
  environments: readonly ProjectBranch[],
  activeBranchId: string | null,
  target: {
    resourceKind?: string;
    resourceId?: string;
    resourceKinds?: readonly string[];
  },
): BranchResourceMatch[] {
  const activeBranch = activeBranchId
    ? environments.find((branch) => branch.id === activeBranchId)
    : undefined;

  // If viewing a forked working copy inside a branch, resolve its Main logical id
  // so sibling branches that forked the same Main resource still match.
  let targetLogicalId = target.resourceId;
  if (target.resourceId && activeBranch?.touched_resources?.length) {
    const own = activeBranch.touched_resources.find(
      (item) =>
        (!target.resourceKind || item.resource_kind === target.resourceKind) &&
        (item.resource_id === target.resourceId ||
          item.logical_resource_id === target.resourceId),
    );
    if (own) targetLogicalId = own.logical_resource_id;
  }

  const kindSet = target.resourceKinds ? new Set(target.resourceKinds) : null;
  const results: BranchResourceMatch[] = [];

  for (const branch of environments) {
    if (branch.status !== "active" || branch.id === activeBranchId) continue;
    const touched = branch.touched_resources ?? [];
    const matches = touched.filter((item) => {
      if (target.resourceId) {
        if (target.resourceKind && item.resource_kind !== target.resourceKind) {
          return false;
        }
        return (
          item.logical_resource_id === targetLogicalId ||
          item.resource_id === target.resourceId
        );
      }
      if (kindSet) {
        return kindSet.has(item.resource_kind);
      }
      return false;
    });
    if (matches.length > 0) {
      results.push({ branch, matches });
    }
  }
  return results;
}
