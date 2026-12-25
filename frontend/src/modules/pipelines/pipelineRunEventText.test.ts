import { describe, expect, it } from "vitest";

import type {
  ManagedPipelineRunEventKind,
  ManagedPipelineRunEventRead,
} from "./managedPipelineRunsApi";
import { formatEventMessage } from "./pipelineRunEventText";

function event(
  kind: ManagedPipelineRunEventKind,
  payload: Record<string, unknown>,
): ManagedPipelineRunEventRead {
  return {
    id: "event-1",
    run_id: "run-1",
    project_id: "project-1",
    node_key: "ingest",
    kind,
    payload,
    emitted_at: "2026-11-01T12:00:00Z",
  };
}

describe("formatEventMessage", () => {
  it("shows a step's failure message", () => {
    expect(
      formatEventMessage(event("node.failed", { message: "bad date" })),
    ).toBe("failed: bad date");
  });

  it("says why a withheld step's details are missing", () => {
    expect(
      formatEventMessage(
        event("node.failed", {
          node_type: "transform",
          attempt: 1,
          content_withheld_reason: "inputs_not_verified",
        }),
      ),
    ).toBe(
      "failed - details withheld because the step's inputs were not verified",
    );
  });

  it("tells an access refresh apart from content the reader cannot read", () => {
    const withheld = (reason: string) =>
      formatEventMessage(
        event("node.failed", {
          node_type: "apply_mapping",
          attempt: 1,
          content_withheld_reason: reason,
        }),
      );
    expect(withheld("access_refreshing")).toBe(
      "failed - details hidden while access is recalculated",
    );
    expect(withheld("inputs_not_readable")).toBe(
      "failed - details withheld because the run saved content you cannot read",
    );
  });
});
