import type { ProjectBranchReviewCheck } from "./api";

export const OVERLAP_CHECK_NAMES = new Set([
  "parallel_relationship_types",
  "overlapping_operation_types",
]);

export const RECONCILABLE_CHECK_NAMES = new Set([
  ...OVERLAP_CHECK_NAMES,
  "branch_sample_entities",
]);

/** Overlap or scratch-entity findings that an operator or agent can reconcile on the branch. */
export function reconcilableChecks(
  checks: readonly ProjectBranchReviewCheck[] | undefined,
): ProjectBranchReviewCheck[] {
  if (!checks?.length) return [];
  return checks.filter(
    (item) =>
      (item.reconcilable || RECONCILABLE_CHECK_NAMES.has(item.name)) &&
      (item.status === "failed" || Boolean(item.count)),
  );
}

/** Structural overlap findings that block merge unless explicitly acknowledged. */
export function blockingOverlapChecks(
  checks: readonly ProjectBranchReviewCheck[] | undefined,
): ProjectBranchReviewCheck[] {
  if (!checks?.length) return [];
  return checks.filter(
    (item) => OVERLAP_CHECK_NAMES.has(item.name) && item.status === "failed",
  );
}

/** Build a concrete, generic prompt for the branch agent to reconcile flagged overlaps. */
export function buildReconcilePrompt(
  branchName: string,
  findings: readonly ProjectBranchReviewCheck[],
): string {
  const lines = [
    `Reconcile the "${branchName}" branch with Main before merging:`,
    "",
  ];
  for (const item of findings) {
    lines.push(`- ${item.detail}`);
    for (const example of item.examples ?? []) {
      lines.push(`  - ${example}`);
    }
  }
  lines.push(
    "",
    "Inspect Main's existing relationship types, operation types, and app modules (including any cross-project ontologyOf(...) readers). Keep genuinely net-new capabilities from this branch, reuse Main's canonical types/operations/sources instead of parallel duplicates, and remove any scratch or test records so the branch merges cleanly.",
  );
  return lines.join("\n");
}
