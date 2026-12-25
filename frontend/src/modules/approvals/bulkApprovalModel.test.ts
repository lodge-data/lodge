import { describe, expect, it } from "vitest";

import type { OperationRunSummary } from "@/modules/approvals/api";
import { sourceText } from "@/lib/i18n";
import {
  bulkApprovalSelectionSummary,
  bulkApproveButtonLabel,
  bulkApproveCopy,
  prioritizeApprovalRun,
  pruneSelectedApprovalIds,
  selectedApprovalRuns,
  toggleAllVisibleApprovals,
} from "@/modules/approvals/bulkApprovalModel";

function run(
  id: string,
  branchId: string | null = null,
  status = "pending_approval",
): OperationRunSummary {
  return {
    id,
    project_id: "project-1",
    operation_type_id: "operation-type-1",
    target_entity_id: "target-1",
    status,
    parameters: {},
    error: null,
    proposed_by: null,
    proposed_by_kind: "agent",
    project_branch_id: branchId,
    created_at: "2026-07-08T00:00:00Z",
    operation_name: "send_campaign_email",
    operation_display_name: "Send campaign email",
    target_entity_name: "St. Mary",
    proposed_by_display_name: null,
  };
}

describe("bulk approval selection model", () => {
  const runs = [run("run-1"), run("run-2", "branch-1"), run("run-3")];

  it("selects and clears all visible approvals without keeping stale ids", () => {
    const selected = toggleAllVisibleApprovals(new Set(["stale"]), runs);
    expect([...selected].sort()).toEqual(["run-1", "run-2", "run-3", "stale"]);

    const cleared = toggleAllVisibleApprovals(selected, runs);
    expect([...cleared]).toEqual(["stale"]);

    const pruned = pruneSelectedApprovalIds(cleared, runs);
    expect([...pruned]).toEqual([]);
  });

  it("resolves selected run objects in visible order", () => {
    expect(
      selectedApprovalRuns(runs, new Set(["run-3", "run-1"])).map((r) => r.id),
    ).toEqual(["run-1", "run-3"]);
  });

  it("puts the request that opened an embedded queue first", () => {
    expect(prioritizeApprovalRun(runs, "run-3").map((r) => r.id)).toEqual([
      "run-3",
      "run-1",
      "run-2",
    ]);
    expect(prioritizeApprovalRun(runs, "missing")).toBe(runs);
  });

  it("summarizes Main and branch selections", () => {
    expect(bulkApprovalSelectionSummary([runs[0]])).toBe("1 Main approval");
    expect(bulkApprovalSelectionSummary([runs[1]])).toBe("1 branch approval");
    expect(bulkApprovalSelectionSummary(runs)).toBe(
      "2 Main and 1 branch approval",
    );
  });

  it("names the approve action for what the selection holds", () => {
    const proposal = run("p", null);
    const held = run("h", null, "pending_output_review");
    const label = (selection: OperationRunSummary[]) =>
      sourceText(bulkApproveButtonLabel(selection));
    expect(label([proposal])).toBe("Approve & run");
    expect(label([held, run("h2", null, "pending_output_review")])).toBe(
      "Approve & apply",
    );
    expect(label([proposal, held])).toBe("Approve selected");
    expect(label([])).toBe("Approve & run");
  });

  it("confirms and reports held output as applied, never as run", () => {
    const held = [
      run("h1", null, "pending_output_review"),
      run("h2", "branch-1", "pending_output_review"),
    ];
    const copy = bulkApproveCopy(held, "1 Main and 1 branch approval");
    expect(sourceText(copy.title)).toBe("Approve and apply 2 agent results?");
    expect(sourceText(copy.confirmLabel)).toBe("Approve & apply");
    expect(sourceText(copy.description)).toContain("will be written");
    expect(sourceText(copy.success(2))).toBe(
      "Approved and applied 2 agent results.",
    );

    const mixed = bulkApproveCopy([run("p"), held[0]], "2 Main approvals");
    expect(sourceText(mixed.title)).toBe("Approve 2 selected items?");
    expect(sourceText(mixed.confirmLabel)).toBe("Approve selected");
    expect(sourceText(mixed.success(2))).toBe("Approved 2 items.");

    const proposals = bulkApproveCopy([run("p")], "1 Main approval");
    expect(sourceText(proposals.title)).toBe("Approve and run 1 operations?");
    expect(sourceText(proposals.success(1))).toBe(
      "Approved and ran 1 operations.",
    );
  });
});
