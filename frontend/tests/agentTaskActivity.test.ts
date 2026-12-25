import { describe, expect, it } from "vitest";

import type { ManagedPipelineRunEventRead } from "@/modules/pipelines/api";
import {
  activityToolSummary,
  pipelineActivityEntries,
} from "@/modules/pipelines/inspectors/agentTaskActivity";

describe("pipelineActivityEntries", () => {
  it("renders rich agent tool events and suppresses generic legacy noise", () => {
    const events: ManagedPipelineRunEventRead[] = [
      event("noise-1", {
        phase_label: "the work",
        message: "the work",
      }),
      event("start-1", {
        phase_label: "Running native replace",
        details: {
          event_type: "tool_start",
          tool: "control_document_workspace",
          tool_call_id: "call-1",
          input_summary: "Requested native replace: workspace: Audit report.",
          input_preview: {
            action: "native_replace",
            source_code: "print('patch document')",
            project_id: "hidden",
          },
          code: "print('patch document')",
        },
      }),
      event("result-1", {
        phase_label: "Finished native replace",
        details: {
          event_type: "tool_result",
          tool: "control_document_workspace",
          tool_call_id: "call-1",
          result_summary: "Completed native replace: page count: 18.",
          result_preview: {
            status: "complete",
            page_count: 18,
            asset_id: "hidden",
          },
          preview: {
            kind: "text",
            text: "Rendered audit report preview",
            truncated: false,
          },
        },
      }),
      event("noise-2", {
        phase_label: "is working",
        message: "is working",
      }),
    ];

    const entries = pipelineActivityEntries(events);

    expect(entries).toHaveLength(1);
    expect(entries[0]).toMatchObject({
      kind: "tool",
      id: "call-1",
      tool: "control_document_workspace",
      input: {
        message: "Requested native replace: workspace: Audit report.",
        action: "native_replace",
        source_code: "print('patch document')",
        code: "print('patch document')",
      },
      result: {
        message: "Completed native replace: page count: 18.",
        status: "complete",
        page_count: 18,
        workspace: { materialized_text: "Rendered audit report preview" },
      },
      isError: false,
    });
    expect(entries[0].kind === "tool" && activityToolSummary(entries[0])).toBe(
      "Completed native replace: page count: 18.",
    );
  });

  it("keeps plan updates structured instead of flattening them to raw JSON", () => {
    const entries = pipelineActivityEntries([
      event("plan-start", {
        phase_label: "Using update plan",
        details: {
          event_type: "tool_start",
          tool: "update_plan",
          tool_call_id: "call-plan",
          input_summary: '{"plan":[{"status":"in_progress","step":"Inspect"}]}',
          input_preview: {
            explanation: "Preparing the deliverable.",
            plan: [{ status: "in_progress", step: "Inspect template" }],
          },
        },
      }),
      event("plan-result", {
        phase_label: "Finished using update plan",
        details: {
          event_type: "tool_result",
          tool: "update_plan",
          tool_call_id: "call-plan",
          result_summary: '{"plan":{"explanation":"Updated","plan":[]}}',
          result_preview: {
            plan: {
              explanation: "Updated after inspection.",
              plan: [{ status: "completed", step: "Inspect template" }],
            },
          },
        },
      }),
    ]);

    expect(entries).toHaveLength(1);
    expect(entries[0]).toMatchObject({
      kind: "tool",
      tool: "update_plan",
      input: {
        explanation: "Preparing the deliverable.",
        plan: [{ status: "in_progress", step: "Inspect template" }],
      },
      result: {
        plan: {
          explanation: "Updated after inspection.",
          plan: [{ status: "completed", step: "Inspect template" }],
        },
      },
    });
    expect(entries[0].kind === "tool" ? entries[0].result?.message : null).toBeUndefined();
  });

  it("parses JSON summary strings instead of showing raw payload text", () => {
    const entries = pipelineActivityEntries([
      event("goal-result", {
        phase_label: "Finished task",
        details: {
          event_type: "tool_result",
          tool: "update_goal",
          tool_call_id: "call-goal",
          result_summary:
            '{"reason":"Created the completed audit report and verified the output.","status":"complete"}',
        },
      }),
    ]);

    expect(entries).toHaveLength(1);
    expect(entries[0]).toMatchObject({
      kind: "tool",
      tool: "update_goal",
      result: {
        message: "Created the completed audit report and verified the output.",
        reason: "Created the completed audit report and verified the output.",
        status: "complete",
      },
    });
    expect(entries[0].kind === "tool" && activityToolSummary(entries[0])).toBe(
      "Created the completed audit report and verified the output.",
    );
  });
});

function event(
  id: string,
  payload: Record<string, unknown>,
): ManagedPipelineRunEventRead {
  return {
    id,
    run_id: "run-1",
    project_id: "project-1",
    node_key: "agent_generate_report",
    kind: "node.progress",
    payload,
    emitted_at: "2026-06-09T17:00:00.000Z",
  };
}
