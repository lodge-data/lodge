import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";

import type { OperationRunSummary } from "@/modules/approvals/api";
import { ReviewEvidenceNotes } from "@/modules/approvals/ReviewEvidenceNotes";

function heldRun(): OperationRunSummary {
  return {
    id: "run-1",
    project_id: "project-1",
    operation_type_id: "type-1",
    target_entity_id: "target-1",
    status: "pending_output_review",
    parameters: {},
    error: null,
    proposed_by: null,
    proposed_by_kind: "agent",
    project_branch_id: null,
    created_at: "2026-09-27T00:00:00Z",
    operation_name: "record_facts",
    operation_display_name: "Record facts",
    target_entity_name: "Contract 7",
    proposed_by_display_name: null,
    editable_fields: {
      parameters: [
        {
          name: "facts",
          label: "Key facts",
          readonly: false,
          value: [
            {
              claim: "Delivery is due in ninety days",
              quote: "ninety (90) days",
              source_document_id: "d1",
              page: 2,
            },
          ],
          schema_fragment: {},
        },
      ],
      target_properties: [],
    },
    result: {
      citation_verification: {
        items: [{ path: "/facts/0", page: 2, status: "verified" }],
      },
    },
  };
}

/** Static-markup rendering (no jsdom in this repo), as ApprovalsBadge.test. */
describe("ReviewEvidenceNotes citation rows", () => {
  it.each(["parameters_withheld", "policy_decision_withheld", "result_withheld"] as const)("labels protected %s explicitly without interpreting an empty decision", (flag) => {
    const run = { ...heldRun(), [flag]: true, editable_fields: null, result: {} };
    const html = renderToStaticMarkup(<ReviewEvidenceNotes run={run} fields={[]} />);
    expect(html).toContain("Some action details are withheld.");
    expect(html).not.toContain("Verified");
    if (flag === "parameters_withheld") expect(html).not.toContain("The agent reported these values");
  });

  it("labels a citation by item, claim snippet and page, not its pointer", () => {
    const html = renderToStaticMarkup(
      <ReviewEvidenceNotes run={heldRun()} fields={[]} />,
    );
    expect(html).toContain(
      "Key facts 1 · “Delivery is due in ninety days” · p. 2",
    );
    expect(html).toContain('title="Delivery is due in ninety days"');
    expect(html).toContain("Verified");
    expect(html).not.toContain("/facts/0");
  });
});
