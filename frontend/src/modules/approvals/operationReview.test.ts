import { describe, expect, it, vi } from "vitest";

import { sourceText } from "@/lib/i18n";
import type { OperationRunSummary } from "@/modules/approvals/api";
import {
  addRecipient,
  computeEdits,
  confirmCopy,
  isRecipientsField,
  parseRecipients,
  removeRecipientAt,
  reportedParameterNames,
  reviewDecisionsFor,
  reviewFields,
  runPersonName,
  serializeRecipients,
  submitReviewDecision,
  updateRecipientAt,
  type ReviewApi,
} from "@/modules/approvals/operationReview";

function run(
  overrides: Partial<OperationRunSummary> = {},
): OperationRunSummary {
  return {
    id: "run-1",
    project_id: "proj-1",
    operation_type_id: "type-1",
    target_entity_id: "entity-1",
    status: "pending_approval",
    parameters: {},
    error: null,
    proposed_by: null,
    proposed_by_kind: "agent",
    project_branch_id: null,
    created_at: "2026-07-05T00:00:00Z",
    operation_name: "send_approved_email",
    operation_display_name: "Send approved email",
    target_entity_name: "Welcome email",
    proposed_by_display_name: null,
    review_decisions: ["approve", "reject"],
    editable_fields: {
      parameters: [
        {
          name: "cc",
          label: "Cc",
          readonly: false,
          value: "cc@example.com",
          schema_fragment: { type: "string", title: "Cc" },
        },
        {
          name: "provider_message_id",
          label: "Provider message id",
          readonly: true,
          value: "msg-1",
          schema_fragment: { type: "string", readonly: true },
        },
      ],
      target_properties: [
        { name: "subject", readonly: false, value: "Hello" },
        { name: "provider_message_id", readonly: true, value: "msg-1" },
      ],
    },
    ...overrides,
  };
}

describe("reviewDecisionsFor", () => {
  it("defaults to approve/reject when unset or empty", () => {
    expect(reviewDecisionsFor(run({ review_decisions: undefined }))).toEqual([
      "approve",
      "reject",
    ]);
    expect(reviewDecisionsFor(run({ review_decisions: [] }))).toEqual([
      "approve",
      "reject",
    ]);
  });

  it("preserves declared decisions, filtering invalid + duplicates", () => {
    expect(
      reviewDecisionsFor(
        run({
          review_decisions: [
            "approve",
            "reject",
            "request_revision",
            "bogus",
            "approve",
          ],
        }),
      ),
    ).toEqual(["approve", "reject", "request_revision"]);
  });
});

describe("reviewFields", () => {
  it("flattens parameters + target properties with readonly + prefilled values", () => {
    const fields = reviewFields(run());
    expect(fields.map((f) => f.key)).toEqual([
      "parameter:cc",
      "parameter:provider_message_id",
      "target_property:subject",
      "target_property:provider_message_id",
    ]);
    const cc = fields.find((f) => f.key === "parameter:cc")!;
    expect(cc.readonly).toBe(false);
    expect(cc.label).toBe("Cc");
    expect(cc.text).toBe("cc@example.com");
    expect(cc.schema).toEqual({ type: "string", title: "Cc" });
    const readonlyParam = fields.find(
      (f) => f.key === "parameter:provider_message_id",
    )!;
    expect(readonlyParam.readonly).toBe(true);
    const subject = fields.find((f) => f.key === "target_property:subject")!;
    expect(subject.readonly).toBe(false);
    expect(subject.label).toBe("Subject");
  });

  it("returns nothing when there is no editable surface", () => {
    expect(reviewFields(run({ editable_fields: null }))).toEqual([]);
  });
});

describe("computeEdits", () => {
  it("returns only changed, non-readonly fields split by scope", () => {
    const fields = reviewFields(run());
    const edits = computeEdits(fields, {
      "parameter:cc": "new-cc@example.com",
      "target_property:subject": "Revised subject",
      // Unchanged + readonly values are ignored.
      "parameter:provider_message_id": "tampered",
      "target_property:provider_message_id": "tampered",
    });
    expect(edits).toEqual({
      parameters: { cc: "new-cc@example.com" },
      targetProperties: { subject: "Revised subject" },
    });
  });

  it("omits scopes with no changes", () => {
    const fields = reviewFields(run());
    expect(computeEdits(fields, {})).toEqual({});
  });
});

const RECIPIENTS = [
  { name: "Fr. Quennell", email: "priest@example.org", role: "priest" },
  { name: "Jane Doe", email: "principal@stmary.org", role: "principal" },
];

function recipientsRun(): OperationRunSummary {
  return run({
    editable_fields: {
      parameters: [],
      target_properties: [
        { name: "subject", readonly: false, value: "Hello" },
        { name: "recipients", readonly: false, value: RECIPIENTS },
      ],
    },
  });
}

describe("recipients editing", () => {
  it("flags only the recipients target property", () => {
    const fields = reviewFields(recipientsRun());
    const recipients = fields.find(
      (f) => f.key === "target_property:recipients",
    )!;
    const subject = fields.find((f) => f.key === "target_property:subject")!;
    expect(isRecipientsField(recipients)).toBe(true);
    expect(isRecipientsField(subject)).toBe(false);
    // The list arrives as JSON text (round-trippable) prefilled from the server.
    expect(recipients.text).toBe(JSON.stringify(RECIPIENTS));
  });

  it("parses and serializes rows round-trip", () => {
    const text = JSON.stringify(RECIPIENTS);
    expect(parseRecipients(text)).toEqual(RECIPIENTS);
    expect(serializeRecipients(parseRecipients(text))).toBe(text);
  });

  it("degrades unparseable / non-array / empty text to an empty list", () => {
    expect(parseRecipients("")).toEqual([]);
    expect(parseRecipients("not json")).toEqual([]);
    expect(parseRecipients('{"email":"x@y.z"}')).toEqual([]);
  });

  it("fills missing keys so every row has name/email/role", () => {
    expect(parseRecipients('[{"email":"solo@x.org"}]')).toEqual([
      { name: "", email: "solo@x.org", role: "" },
    ]);
  });

  it("adds, updates, and removes rows immutably", () => {
    const added = addRecipient(RECIPIENTS);
    expect(added).toHaveLength(3);
    expect(added[2]).toEqual({ name: "", email: "", role: "" });
    expect(RECIPIENTS).toHaveLength(2); // original untouched

    const updated = updateRecipientAt(RECIPIENTS, 1, {
      email: "new@stmary.org",
    });
    expect(updated[1].email).toBe("new@stmary.org");
    expect(updated[0]).toEqual(RECIPIENTS[0]);

    const removed = removeRecipientAt(RECIPIENTS, 0);
    expect(removed).toEqual([RECIPIENTS[1]]);
  });

  it("computeEdits emits the edited recipients array under targetProperties", () => {
    const fields = reviewFields(recipientsRun());
    const next = addRecipient(RECIPIENTS);
    const edits = computeEdits(fields, {
      "target_property:recipients": serializeRecipients(next),
    });
    expect(edits).toEqual({ targetProperties: { recipients: next } });
  });

  it("computeEdits ignores an untouched recipients list", () => {
    const fields = reviewFields(recipientsRun());
    expect(computeEdits(fields, {})).toEqual({});
    // Re-serializing the identical list is not a change either.
    expect(
      computeEdits(fields, {
        "target_property:recipients": serializeRecipients(RECIPIENTS),
      }),
    ).toEqual({});
  });
});

type Mocks = Record<keyof ReviewApi, ReturnType<typeof vi.fn>>;

function mockApi(): Mocks {
  return {
    updateParameters: vi.fn().mockResolvedValue(undefined),
    updateTargetProperties: vi.fn().mockResolvedValue(undefined),
    approve: vi.fn().mockResolvedValue(undefined),
    execute: vi.fn().mockResolvedValue(undefined),
    reject: vi.fn().mockResolvedValue(undefined),
    requestRevision: vi.fn().mockResolvedValue(undefined),
  };
}

describe("submitReviewDecision", () => {
  it("keeps the review mounted when execution needs a connection", async () => {
    const api = mockApi();
    api.execute.mockRejectedValue(new Error("Needs connection"));
    const onApproved = vi.fn();
    await expect(
      submitReviewDecision({
        run: run(),
        decision: "approve",
        edits: {},
        api: api as unknown as ReviewApi,
        onApproved,
      }),
    ).rejects.toThrow("Needs connection");
    expect(onApproved).not.toHaveBeenCalled();
  });

  it("approve persists edits then approves and executes, in order", async () => {
    const api = mockApi();
    const order: string[] = [];
    for (const key of [
      "updateParameters",
      "updateTargetProperties",
      "approve",
      "execute",
    ] as const) {
      api[key].mockImplementation(async () => {
        order.push(key);
      });
    }
    await submitReviewDecision({
      run: run(),
      decision: "approve",
      edits: {
        parameters: { cc: "x@example.com" },
        targetProperties: { subject: "Edited" },
      },
      api: api as unknown as ReviewApi,
      onApproved: () => {
        order.push("onApproved");
      },
    });
    expect(order).toEqual([
      "updateParameters",
      "updateTargetProperties",
      "approve",
      "execute",
      "onApproved",
    ]);
    expect(api.updateParameters).toHaveBeenCalledWith("run-1", {
      cc: "x@example.com",
    });
    expect(api.updateTargetProperties).toHaveBeenCalledWith("run-1", {
      subject: "Edited",
    });
    expect(api.reject).not.toHaveBeenCalled();
    expect(api.requestRevision).not.toHaveBeenCalled();
  });

  it("approve with no edits skips the edit endpoints", async () => {
    const api = mockApi();
    await submitReviewDecision({
      run: run(),
      decision: "approve",
      edits: {},
      api: api as unknown as ReviewApi,
    });
    expect(api.updateParameters).not.toHaveBeenCalled();
    expect(api.updateTargetProperties).not.toHaveBeenCalled();
    expect(api.approve).toHaveBeenCalledWith("run-1", null);
    expect(api.execute).toHaveBeenCalledWith("run-1");
  });

  it("request_revision calls only the transition (edits discarded)", async () => {
    const api = mockApi();
    await submitReviewDecision({
      run: run(),
      decision: "request_revision",
      edits: { parameters: { cc: "ignored" } },
      api: api as unknown as ReviewApi,
    });
    expect(api.requestRevision).toHaveBeenCalledWith("run-1");
    expect(api.updateParameters).not.toHaveBeenCalled();
    expect(api.approve).not.toHaveBeenCalled();
    expect(api.execute).not.toHaveBeenCalled();
  });

  it("reject calls only cancel", async () => {
    const api = mockApi();
    await submitReviewDecision({
      run: run(),
      decision: "reject",
      edits: {},
      api: api as unknown as ReviewApi,
    });
    expect(api.reject).toHaveBeenCalledWith("run-1");
    expect(api.approve).not.toHaveBeenCalled();
    expect(api.requestRevision).not.toHaveBeenCalled();
  });
});

describe("agent output review", () => {
  const held = () =>
    run({
      status: "pending_output_review",
      result: { reported_parameters: ["cc", 7] },
    });

  it("approve writes the held output without a separate execute", async () => {
    const api = mockApi();
    await submitReviewDecision({
      run: { ...held(), review_version: "v-read" },
      decision: "approve",
      edits: {},
      api: api as unknown as ReviewApi,
    });
    expect(api.approve).toHaveBeenCalledWith("run-1", "v-read");
    expect(api.execute).not.toHaveBeenCalled();
  });

  it("approves at the version the reviewer's own edits produced", async () => {
    const api = mockApi();
    api.updateParameters.mockResolvedValue({ review_version: "v-params" });
    api.updateTargetProperties.mockResolvedValue({
      review_version: "v-props",
    });
    await submitReviewDecision({
      run: { ...held(), review_version: "v-read" },
      decision: "approve",
      edits: {
        parameters: { cc: "fixed@example.com" },
        targetProperties: { subject: "Edited" },
      },
      api: api as unknown as ReviewApi,
    });
    expect(api.updateParameters).toHaveBeenCalledWith("run-1", {
      cc: "fixed@example.com",
    });
    expect(api.approve).toHaveBeenCalledWith("run-1", "v-props");
    expect(api.execute).not.toHaveBeenCalled();
  });

  it("names the parameters the agent reported, only for held output", () => {
    expect([...reportedParameterNames(held())]).toEqual(["cc"]);
    expect(
      reportedParameterNames(run({ result: { reported_parameters: ["cc"] } }))
        .size,
    ).toBe(0);
    expect(
      reportedParameterNames(run({ status: "pending_output_review" })).size,
    ).toBe(0);
  });

  it("asks to apply the agent's result rather than run the operation", () => {
    expect(sourceText(confirmCopy("approve", held()).confirmLabel)).toContain(
      "Approve & apply",
    );
    expect(sourceText(confirmCopy("approve", run()).confirmLabel)).toContain(
      "Approve & run",
    );
    expect(confirmCopy("reject", held()).destructive).toBe(true);
  });
});

describe("runPersonName", () => {
  it("names whoever decided a reviewed run", () => {
    expect(
      runPersonName(
        run({
          status: "succeeded",
          proposed_by_display_name: "Ana Proposer",
          approved_by_display_name: "Bo Approver",
          executed_by_display_name: "Cy Runner",
        }),
      ),
    ).toBe("Bo Approver");
  });

  it("names whoever ran a run that executed without review", () => {
    expect(
      runPersonName(
        run({
          status: "succeeded",
          proposed_by_display_name: "Ana Proposer",
          executed_by_display_name: "Cy Runner",
        }),
      ),
    ).toBe("Cy Runner");
  });

  it("falls back to the proposer when nobody ran it yet", () => {
    expect(
      runPersonName(run({ proposed_by_display_name: "Ana Proposer" })),
    ).toBe("Ana Proposer");
  });

  it("names nobody when the run names no one the caller may see", () => {
    expect(runPersonName(run({ executed_by_display_name: null }))).toBeNull();
  });
});
