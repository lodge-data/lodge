import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

// ChatActivityRichResult transitively imports force-graph, which dereferences
// `window` at module scope and cannot load in the node test environment. The
// collapsed-summary tests never render rich results, so stub it out.
vi.mock("@/modules/research-agent/ChatActivityRichResult", () => ({
  renderChatActivityRichResult: () => null,
}));

import type { ContentBlock } from "@/hooks/useResearchStream";
import { defineSourceText } from "@/lib/i18n";
import {
  summarizeActivityWork,
  type ActivityWorkStep,
} from "@/modules/agent-activity/AgentActivityModel";
import { ActivityWorkBadges } from "@/modules/agent-activity/AgentActivityTranscript";
import { ToolGroup } from "@/modules/research-agent/ChatActivityGroup";
import { summarizeWorkGroupBlocks } from "@/modules/research-agent/ChatActivityModel";

const humanize = (name: string) => name.replace(/_/g, " ");

describe("summarizeActivityWork", () => {
  it("counts steps, hard errors, and soft needs-attention results separately", () => {
    const steps: ActivityWorkStep[] = [
      { tool: "search_documents", result: { status: "ok" }, isError: false },
      {
        tool: "run_python",
        result: { error: "division by zero" },
        isError: true,
      },
      {
        tool: "build_workspace_asset",
        result: { blocked: true, message: "missing trigger config" },
        isError: false,
      },
      { tool: "run_python", result: { error: "timeout" }, isError: true },
      {
        tool: "control_document_workspace",
        result: { status: "ok" },
        isError: false,
      },
    ];

    const summary = summarizeActivityWork(steps, humanize);

    expect(summary.stepCount).toBe(5);
    expect(summary.errorCount).toBe(2);
    expect(summary.attentionCount).toBe(1);
  });

  it("labels the last action with the most recent non-bookkeeping tool", () => {
    const summary = summarizeActivityWork(
      [
        { tool: "search_documents", result: { status: "ok" }, isError: false },
        {
          tool: "control_document_workspace",
          result: { status: "ok" },
          isError: false,
        },
        { tool: "update_plan", result: { status: "ok" }, isError: false },
        { tool: "update_goal", result: { status: "complete" }, isError: false },
      ],
      humanize,
    );

    expect(summary.lastActionLabel).toBe("control document workspace");
  });

  it("does not badge recovered workflow-generation blockers as unresolved attention", () => {
    const summary = summarizeActivityWork(
      [
        {
          tool: "build_workspace_asset",
          result: { blocked: true, message: "missing connector node" },
          isError: false,
        },
        {
          tool: "build_workspace_asset",
          result: { blocked: true, message: "missing trigger" },
          isError: false,
        },
        {
          tool: "build_workspace_asset",
          result: {
            render_hint: "pipeline_generated_workflow",
            managed_pipeline: { status: "active" },
          },
          isError: false,
        },
        {
          tool: "update_goal",
          result: { goal: { status: "complete" } },
          isError: false,
        },
      ],
      humanize,
    );

    expect(summary.errorCount).toBe(0);
    expect(summary.attentionCount).toBe(0);
  });

  it("counts unavailable visual verification as needs attention", () => {
    const summary = summarizeActivityWork(
      [
        {
          tool: "run_python",
          result: {
            visual_verification_unavailable: true,
            visual_verification_unavailable_reason:
              "Images were not sent to the model.",
          },
          isError: false,
        },
      ],
      humanize,
    );

    expect(summary.errorCount).toBe(0);
    expect(summary.attentionCount).toBe(1);
  });

  it("drops plan/goal bookkeeping from work summaries", () => {
    const summary = summarizeActivityWork(
      [
        { tool: "create_goal", result: { status: "ok" }, isError: false },
        { tool: "update_plan", result: { status: "ok" }, isError: false },
      ],
      humanize,
    );

    expect(summary).toEqual({
      stepCount: 0,
      errorCount: 0,
      attentionCount: 0,
      lastActionLabel: null,
    });
  });

  it("returns an empty summary for no steps", () => {
    const summary = summarizeActivityWork([], humanize);

    expect(summary).toEqual({
      stepCount: 0,
      errorCount: 0,
      attentionCount: 0,
      lastActionLabel: null,
    });
  });
});

describe("summarizeWorkGroupBlocks", () => {
  it("derives the summary from completed tool results only", () => {
    const blocks: ContentBlock[] = [
      { type: "thinking", text: "Checking the documents first." },
      {
        type: "tool_start",
        tool: "search_documents",
        input: { query: "audit findings" },
        toolCallId: "call-1",
      },
      {
        type: "tool_result",
        tool: "search_documents",
        result: { row_count: 4 },
        toolCallId: "call-1",
        isError: false,
      },
      { type: "text", text: "Now updating the workspace." },
      {
        type: "tool_result",
        tool: "build_workspace_asset",
        result: { error: "workspace not found" },
        toolCallId: "call-2",
        isError: true,
      },
      {
        // Pending start without a result: not a completed step.
        type: "tool_start",
        tool: "control_document_workspace",
        input: {},
        toolCallId: "call-3",
      },
    ];

    const summary = summarizeWorkGroupBlocks(blocks);

    expect(summary.stepCount).toBe(2);
    expect(summary.errorCount).toBe(1);
    expect(summary.attentionCount).toBe(0);
    // Uses the chat tool labels, not raw underscore names.
    expect(summary.lastActionLabel).toBe("Updated workspace");
  });

  it("uses a completed shell call's semantic purpose in collapsed activity", () => {
    const blocks: ContentBlock[] = [
      {
        type: "tool_start",
        tool: "execute_shell",
        input: {
          command:
            'lodge call control_workflow_automation --json \'{"action":"get_run","run_id":"run-1"}\'',
        },
        toolCallId: "call-shell",
      },
      {
        type: "tool_result",
        tool: "execute_shell",
        result: { ok: true, returncode: 0 },
        toolCallId: "call-shell",
        isError: false,
      },
    ];

    expect(summarizeWorkGroupBlocks(blocks).lastActionLabel).toBe(
      "Inspect pipeline run",
    );
  });
});

describe("ActivityWorkBadges", () => {
  it("renders red failed and amber needs-attention count pills", () => {
    const html = renderToStaticMarkup(
      <ActivityWorkBadges errorCount={3} attentionCount={1} />,
    );

    expect(html).toContain("3 failed");
    expect(html).toContain("text-destructive");
    expect(html).toContain("1 needs attention");
    expect(html).toContain("amber");
  });

  it("pluralizes the attention badge", () => {
    const html = renderToStaticMarkup(
      <ActivityWorkBadges errorCount={0} attentionCount={2} />,
    );

    expect(html).toContain("2 need attention");
    expect(html).not.toContain("failed");
  });

  it("renders nothing when every step succeeded", () => {
    const html = renderToStaticMarkup(
      <ActivityWorkBadges errorCount={0} attentionCount={0} />,
    );

    expect(html).toBe("");
  });
});

describe("ToolGroup collapsed summary", () => {
  const toolResult = (
    id: string,
    tool: string,
    result: Record<string, unknown>,
    isError: boolean,
  ): ContentBlock => ({
    type: "tool_result",
    tool,
    result,
    toolCallId: id,
    isError,
  });

  const renderCollapsed = (blocks: ContentBlock[]) =>
    renderToStaticMarkup(
      <ToolGroup
        blocks={blocks.map((block, index) => ({ block, index }))}
        toolCallCount={
          blocks.filter((block) => block.type === "tool_result").length
        }
        toolInputByCallId={new Map()}
      />,
    );

  it("shows what was done and counts the steps that failed", () => {
    const html = renderCollapsed([
      toolResult("call-1", "search_documents", { row_count: 2 }, false),
      toolResult("call-2", "run_python", { error: "boom" }, true),
      toolResult(
        "call-3",
        "control_document_workspace",
        { status: "ok" },
        false,
      ),
    ]);

    expect(html).toContain("1 failed");
    expect(html).toContain(
      "Ran 1 command, inspected 1 item, and ran 1 search",
    );
  });

  it("omits badges when no step failed or needs attention", () => {
    const html = renderCollapsed([
      toolResult("call-1", "search_documents", { row_count: 2 }, false),
      toolResult(
        "call-2",
        "control_document_workspace",
        { status: "ok" },
        false,
      ),
    ]);

    expect(html).not.toContain("failed");
    expect(html).not.toContain("attention");
  });

  it("collapses a single tool update instead of rendering the full tool card", () => {
    const html = renderCollapsed([
      toolResult(
        "call-1",
        "control_workflow_automation",
        {
          render_hint: "pipeline_generated_workflow",
          managed_pipeline: {
            name: "Emails",
            status: "draft",
          },
        },
        false,
      ),
    ]);

    expect(html).toContain("Updated pipeline");
    expect(html).not.toContain("Activity");
    expect(html).not.toContain("Email");
  });

  it("shows a timed semantic shimmer and keeps the tool list collapsed while running", () => {
    const html = renderToStaticMarkup(
      <ToolGroup
        blocks={[
          {
            block: {
              type: "tool_start",
              tool: "query_workflow_automation",
              input: { action: "get_run" },
              toolCallId: "call-running",
            },
            index: 0,
          },
        ]}
        toolInputByCallId={new Map()}
        liveStatus={{
          label: defineSourceText("Inspect pipeline run"),
          detail: null,
          phase: "inspect",
          tool: "query_workflow_automation",
        }}
        projectId="project-1"
      />,
    );

    expect(html).toContain("Working for 0s");
    expect(html).toContain("Inspect pipeline run");
    expect(html).toContain("lodge-thinking-shimmer");
    expect(html).toContain('aria-expanded="false"');
    expect(html).not.toContain("Activity");
    expect(html).not.toContain(
      "rounded-md border border-border/50 bg-muted/20",
    );
  });
});
