import { describe, expect, it } from "vitest";
import { sourceText } from "@/lib/i18n";

import {
  describeAgentStatusAtElapsed,
  getLiveAgentStatusFromBlocks,
  getLatestLiveAgentStatus,
  humanizeLiveToolName,
  summarizeWorkGroupBlocks,
} from "./ChatActivityModel";

describe("live agent status", () => {
  it("describes in-flight work in the present tense", () => {
    expect(humanizeLiveToolName("query_workflow_automation")).toBe(
      "Checking pipelines",
    );
    expect(humanizeLiveToolName("control_workflow_automation")).toBe(
      "Updating pipeline",
    );
  });

  it("uses the in-flight label for an operator-facing inspection", () => {
    expect(
      getLiveAgentStatusFromBlocks(
        [
          {
            type: "tool_start",
            tool: "query_ontology_workspace",
            input: {},
            toolCallId: "call-1",
          },
        ],
        true,
      ),
    ).toEqual({
      label: "Checking data map",
      detail: "Reading current state · no changes saved yet",
      phase: "inspect",
      tool: "query_ontology_workspace",
    });
  });

  it("derives the semantic purpose for an in-flight shell call", () => {
    expect(
      getLiveAgentStatusFromBlocks(
        [
          {
            type: "tool_start",
            tool: "execute_shell",
            input: {
              command:
                "lodge call control_workflow_automation --json '{\"action\":\"get_run\",\"run_id\":\"run-1\"}'",
            },
            toolCallId: "call-shell",
          },
        ],
        true,
      ),
    ).toMatchObject({
      label: "Inspect pipeline run",
      tool: "execute_shell",
    });
  });

  it("makes a slow inspection explicit without claiming a mutation", () => {
    const status = getLiveAgentStatusFromBlocks(
      [
        {
          type: "tool_start",
          tool: "query_ontology_workspace",
          input: {},
          toolCallId: "call-1",
        },
      ],
      true,
    );
    expect(status && describeAgentStatusAtElapsed(status, 45)).toMatchObject({
      label: "Still checking data map",
      detail:
        "No changes have been saved. Stop and retry if this does not finish.",
      phase: "inspect",
    });
  });

  it("suppresses repetitive pipeline inspection chrome", () => {
    const blocks = [
      {
        type: "tool_start" as const,
        tool: "query_workflow_automation",
        input: {},
        toolCallId: "call-query",
      },
      {
        type: "tool_result" as const,
        tool: "query_workflow_automation",
        result: {},
        toolCallId: "call-query",
        isError: false,
      },
      { type: "phase" as const, phase: "thinking" as const },
    ];

    expect(getLiveAgentStatusFromBlocks(blocks, true)).toBeNull();
    expect(summarizeWorkGroupBlocks(blocks)).toEqual({
      stepCount: 0,
      errorCount: 0,
      attentionCount: 0,
      lastActionLabel: null,
    });
  });

  it("shares the latest live phase with the affected workspace", () => {
    expect(
      getLatestLiveAgentStatus(
        [
          {
            id: "assistant-1",
            role: "assistant",
            blocks: [
              {
                type: "tool_start",
                tool: "control_workflow_automation",
                input: { action: "patch_node" },
                toolCallId: "call-2",
              },
            ],
          },
        ],
        true,
      ),
    ).toMatchObject({
      label: "Updating pipeline",
      phase: "change",
      tool: "control_workflow_automation",
    });
  });
});

describe("live progress markers", () => {
  it("shows a drafting status with char progress while tool args stream", () => {
    const status = getLiveAgentStatusFromBlocks(
      [
        {
          type: "tool_pending",
          tool: "control_operations_workspace",
          toolCallId: "call-9",
          chars: 12400,
        },
      ],
      true,
    );
    expect(status?.phase).toBe("draft");
    expect(status && sourceText(status.label).toLowerCase()).toContain(
      "drafting",
    );
    expect(status?.detail).toContain("12.4k");
  });

  it("shows compacting while a context compaction runs", () => {
    const status = getLiveAgentStatusFromBlocks(
      [{ type: "phase", phase: "compacting" }],
      true,
    );
    expect(status?.phase).toBe("compact");
    expect(status?.label).toBe("Compacting context");
  });

  it("says the AI service is failing while the step is asked again", () => {
    const status = getLiveAgentStatusFromBlocks(
      [{ type: "phase", phase: "waiting" }],
      true,
    );
    expect(status?.label).toBe("The AI service is having trouble");
    expect(status && describeAgentStatusAtElapsed(status, 120)).toEqual(status);
  });

  it("shows thinking while the model call is in flight", () => {
    const status = getLiveAgentStatusFromBlocks(
      [
        {
          type: "tool_result",
          tool: "query_ontology_workspace",
          result: {},
          toolCallId: "call-1",
          isError: false,
        },
        { type: "phase", phase: "thinking" },
      ],
      true,
    );
    expect(status?.phase).toBe("thinking");
    expect(status?.label).toBe("Thinking");
  });

  it("keeps char progress in the long-running draft description", () => {
    const long = describeAgentStatusAtElapsed(
      {
        label: "Drafting update workspace",
        detail: "31.0k characters written so far",
        phase: "draft",
        tool: "control_operations_workspace",
      },
      120,
    );
    expect(long.label).toBe("Still drafting update workspace");
    expect(long.detail).toContain("31.0k");
  });
});
