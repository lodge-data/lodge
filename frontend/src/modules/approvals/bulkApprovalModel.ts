import {
  isAgentOutputReview,
  type OperationRunSummary,
} from "@/modules/approvals/api";
import { defineSourceText, defineText, type LocalizedText } from "@/lib/i18n";

export function visibleApprovalIds(
  runs: OperationRunSummary[] | null,
): string[] {
  return runs?.map((run) => run.id) ?? [];
}

export function pruneSelectedApprovalIds(
  selectedIds: Set<string>,
  runs: OperationRunSummary[] | null,
): Set<string> {
  const visible = new Set(visibleApprovalIds(runs));
  return new Set([...selectedIds].filter((id) => visible.has(id)));
}

export function toggleAllVisibleApprovals(
  selectedIds: Set<string>,
  runs: OperationRunSummary[] | null,
): Set<string> {
  const visibleIds = visibleApprovalIds(runs);
  if (visibleIds.length === 0) return new Set();
  const allSelected = visibleIds.every((id) => selectedIds.has(id));
  if (allSelected)
    return new Set([...selectedIds].filter((id) => !visibleIds.includes(id)));
  return new Set([...selectedIds, ...visibleIds]);
}

export function selectedApprovalRuns(
  runs: OperationRunSummary[] | null,
  selectedIds: Set<string>,
): OperationRunSummary[] {
  return (runs ?? []).filter((run) => selectedIds.has(run.id));
}

/** Keep server order, except for the request that opened an embedded review
 * queue. The operator sees the action they just took before older backlog. */
export function prioritizeApprovalRun(
  runs: OperationRunSummary[] | null,
  requestedRunId: string | undefined,
): OperationRunSummary[] {
  if (!runs) return [];
  const index = requestedRunId
    ? runs.findIndex((run) => run.id === requestedRunId)
    : -1;
  if (index <= 0) return runs;
  return [runs[index], ...runs.slice(0, index), ...runs.slice(index + 1)];
}

export function bulkApprovalSelectionSummary(
  runs: OperationRunSummary[],
): string {
  const branch = runs.filter((run) => run.project_branch_id).length;
  const main = runs.length - branch;
  if (branch > 0 && main > 0) {
    return defineSourceText(
      "{main} Main and {branch, plural, one {# branch approval} other {# branch approvals}}",
      { main, branch },
    );
  }
  if (branch > 0) {
    return defineSourceText(
      "{count, plural, one {# branch approval} other {# branch approvals}}",
      { count: branch },
    );
  }
  return defineSourceText(
    "{count, plural, one {# Main approval} other {# Main approvals}}",
    { count: main },
  );
}

/** What approving a set of runs does: run proposals, write agents' held
 * output, or both. Drives copy that is true for every run in the set. */
export type BulkApproveKind = "run" | "apply" | "mixed";

export function bulkApproveKind(runs: OperationRunSummary[]): BulkApproveKind {
  const held = runs.filter(isAgentOutputReview).length;
  if (held === 0) return "run";
  return held === runs.length ? "apply" : "mixed";
}

const BULK_APPROVE_BUTTON_LABELS: Record<BulkApproveKind, LocalizedText> = {
  run: defineText("Approve & run"),
  apply: defineText("Approve & apply"),
  mixed: defineText("Approve selected"),
};

/** The bulk bar's approve label: true for every run it would approve. The
 * single-run card says "Approve & apply" for held agent output, so this does
 * too; a mixed set gets a label that holds for both kinds. */
export function bulkApproveButtonLabel(
  runs: OperationRunSummary[],
): LocalizedText {
  return BULK_APPROVE_BUTTON_LABELS[bulkApproveKind(runs)];
}

export interface BulkApproveCopy {
  title: LocalizedText;
  description: LocalizedText;
  confirmLabel: LocalizedText;
  /** The result toast, for the count the server reports as succeeded. */
  success: (succeeded: number) => LocalizedText;
}

/** Bulk-approve confirmation and result copy for the selected runs.
 * ``summary`` is the Main/branch breakdown. */
export function bulkApproveCopy(
  runs: OperationRunSummary[],
  summary: string,
): BulkApproveCopy {
  const count = runs.length;
  const kind = bulkApproveKind(runs);
  if (kind === "apply") {
    return {
      title: defineText(
        "Approve and apply {count, plural, one {# agent result} other {# agent results}}?",
        { count },
      ),
      description: defineText(
        "The values the agents reported for {summary} will be written in their current project workspaces.",
        { summary },
      ),
      confirmLabel: defineText("Approve & apply"),
      success: (succeeded) =>
        defineText(
          "Approved and applied {count, plural, one {# agent result} other {# agent results}}.",
          { count: succeeded },
        ),
    };
  }
  if (kind === "mixed") {
    return {
      title: defineText(
        "Approve {count, plural, one {# selected item} other {# selected items}}?",
        { count },
      ),
      description: defineText(
        "For {summary}, proposed operations will run and agent results will be written, in their current project workspaces.",
        { summary },
      ),
      confirmLabel: defineText("Approve selected"),
      success: (succeeded) =>
        defineText("Approved {count, plural, one {# item} other {# items}}.", {
          count: succeeded,
        }),
    };
  }
  return {
    title: defineText("Approve and run {value0} operations?", {
      value0: count,
    }),
    description: defineText(
      "This will approve and execute {value0} in their current project workspaces.",
      { value0: summary },
    ),
    confirmLabel: defineText("Approve and run"),
    success: (succeeded) =>
      defineText("Approved and ran {value0} operations.", {
        value0: succeeded,
      }),
  };
}
