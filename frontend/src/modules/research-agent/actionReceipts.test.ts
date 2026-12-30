import { describe, expect, it } from "vitest";

import { actionReceiptsFromBlocks, readableDetails, receiptHref } from "./actionReceipts";

describe("ontology action receipts", () => {
  it("keeps a successful mutation visible outside the collapsed tool log", () => {
    const receipts = actionReceiptsFromBlocks([
      {
        block: {
          type: "tool_result",
          result: {
            action_receipt: {
              title: "Resolution run started",
              status: "Queued",
              details: [{ label: "Entity type", value: "basketball_team" }],
              target: {
                workspace_type: "ontology",
                workspace_id: "workspace-1",
                section: "resolution",
                entity_type: "basketball_team",
                run_id: "run-1",
              },
            },
          },
        },
      },
    ]);

    expect(receipts).toHaveLength(1);
    expect(receipts[0].title).toBe("Resolution run started");
    expect(receiptHref(receipts[0].target, "project-1")).toBe(
      "/projects/project-1/ontology-studio/workspace-1?section=resolution&entity_type=basketball_team&run_id=run-1",
    );
  });

  it("leaves out ids nobody can read", () => {
    const name = { label: "Mapping", value: "Orders" };
    const run = { label: "Run", value: "260e1340-fd19-41af-a455-d278f53df426" };
    expect(
      readableDetails({
        title: "Started loading records",
        status: "Queued",
        details: [name, run],
        target: {},
      }),
    ).toEqual([name]);
  });

  it("does not render receipts for failed tool results", () => {
    expect(
      actionReceiptsFromBlocks([
        {
          block: {
            type: "tool_result",
            isError: true,
            result: { action_receipt: { title: "Wrong" } },
          },
        },
      ]),
    ).toEqual([]);
  });
});
