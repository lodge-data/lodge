import { describe, expect, it } from "vitest";
import {
  compactWorkspaceHistory,
  type WorkspaceSnapshot,
} from "../src/hooks/useWorkspaceTabs";
import { workspaceRefFromState } from "../src/modules/snapshots/api";
import {
  findLatestTabToolCallId,
  isTabToolName,
  isTabToolResultPayload,
} from "../src/modules/research-agent/tabToolGuards";
import type { ChatMessage } from "../src/hooks/useResearchStream";

function networkSnapshot(id: string): WorkspaceSnapshot {
  return {
    workspaceType: "network",
    workspaceData: {
      center_entity_id: id,
      max_nodes: 100,
      size_metric: "pagerank",
      color_mode: "entity_type",
    },
  };
}

function tableSnapshot(id: string): WorkspaceSnapshot {
  return {
    workspaceType: "table",
    workspaceData: {
      table_id: id,
    },
  };
}

describe("compactWorkspaceHistory", () => {
  it("removes adjacent duplicate workspace states", () => {
    const alpha = networkSnapshot("alpha");
    const beta = networkSnapshot("beta");
    const table = tableSnapshot("table-1");

    const result = compactWorkspaceHistory(
      [alpha, alpha, beta, beta, table, table],
      5,
    );

    expect(result.history).toEqual([alpha, beta, table]);
    expect(result.historyIndex).toBe(2);
  });

  it("remaps the active index to the compacted entry", () => {
    const alpha = networkSnapshot("alpha");
    const beta = networkSnapshot("beta");
    const gamma = networkSnapshot("gamma");

    const result = compactWorkspaceHistory(
      [alpha, alpha, beta, beta, gamma],
      3,
    );

    expect(result.history).toEqual([alpha, beta, gamma]);
    expect(result.historyIndex).toBe(1);
  });

  it("preserves non-adjacent identical states", () => {
    const alpha = networkSnapshot("alpha");
    const beta = networkSnapshot("beta");

    const result = compactWorkspaceHistory([alpha, beta, alpha], 2);

    expect(result.history).toEqual([alpha, beta, alpha]);
    expect(result.historyIndex).toBe(2);
  });
});

describe("workspaceRefFromState", () => {
  it("maps transform workspace state to a persisted transform pointer", () => {
    expect(
      workspaceRefFromState("transform", {
        transform_id: "00000000-0000-4000-8000-000000000123",
      }),
    ).toEqual({
      kind: "transform",
      id: "00000000-0000-4000-8000-000000000123",
    });
  });
});

// ---------------------------------------------------------------------------
// Tab-tool replay-guard helpers
// ---------------------------------------------------------------------------
//
// These guard ``ResearchView``'s tab-tool dedup ref against historical
// replays when a conversation is loaded. The bug they fix: loading any
// conversation whose history contained a tab-syncing tool result would
// slam the freshly-fetched ``/seed`` tabs with whatever historical
// state was embedded in the most recent past tool_result -- the visible
// symptom was tabs from a prior turn surfacing in the current view, and
// a "creating a new tab silently replaces the existing one" race when
// the historical state fired after a live ``openTab`` POST settled.

describe("isTabToolName", () => {
  it("accepts agent tools that can return tab state", () => {
    expect(isTabToolName("open_workspace_tab")).toBe(true);
    expect(isTabToolName("close_workspace_tab")).toBe(true);
    expect(isTabToolName("switch_active_workspace")).toBe(true);
    expect(isTabToolName("read_workspace_state")).toBe(true);
    expect(isTabToolName("build_workspace_asset")).toBe(true);
  });
  it("rejects other tools", () => {
    expect(isTabToolName("control_network")).toBe(false);
    expect(isTabToolName("query_documents")).toBe(false);
    expect(isTabToolName("")).toBe(false);
  });
});

describe("isTabToolResultPayload", () => {
  it("accepts a payload with a tabs array", () => {
    expect(isTabToolResultPayload({ tabs: [], active_tab_id: null })).toBe(
      true,
    );
  });
  it("rejects payloads without a tabs array", () => {
    expect(isTabToolResultPayload({ active_tab_id: "abc" })).toBe(false);
    expect(isTabToolResultPayload(null)).toBe(false);
    expect(isTabToolResultPayload("foo")).toBe(false);
  });
});

describe("findLatestTabToolCallId", () => {
  function tabToolResultBlock(toolCallId: string, tool = "open_workspace_tab") {
    return {
      type: "tool_result" as const,
      tool,
      result: { tabs: [], active_tab_id: null },
      toolCallId,
      isError: false,
      autoApply: false,
    };
  }
  function textBlock(text: string) {
    return { type: "text" as const, text };
  }

  it("returns the latest tab-tool toolCallId across messages", () => {
    const messages: ChatMessage[] = [
      {
        id: "m1",
        role: "assistant",
        blocks: [tabToolResultBlock("tc-1")],
      },
      {
        id: "m2",
        role: "user",
        blocks: [textBlock("hi")],
      },
      {
        id: "m3",
        role: "assistant",
        blocks: [tabToolResultBlock("tc-2"), tabToolResultBlock("tc-3")],
      },
    ];
    expect(findLatestTabToolCallId(messages)).toBe("tc-3");
  });

  it("returns null when no tab-tool result is present", () => {
    const messages: ChatMessage[] = [
      {
        id: "m1",
        role: "assistant",
        blocks: [
          textBlock("hello"),
          {
            type: "tool_result" as const,
            tool: "query_documents",
            result: {},
            toolCallId: "tc-x",
            isError: false,
          },
        ],
      },
    ];
    expect(findLatestTabToolCallId(messages)).toBeNull();
  });

  it("returns null for an empty message list", () => {
    expect(findLatestTabToolCallId([])).toBeNull();
  });

  it("ignores user-message blocks", () => {
    const messages: ChatMessage[] = [
      {
        id: "m1",
        role: "user",
        // Type-impossible in production, but ensure the guard doesn't
        // pick a tab-tool toolCallId out of a user message even if
        // some upstream bug stuffed one in.
        blocks: [tabToolResultBlock("tc-user-shouldnt-match")],
      },
    ];
    expect(findLatestTabToolCallId(messages)).toBeNull();
  });

  it("skips blocks with empty toolCallId", () => {
    const messages: ChatMessage[] = [
      {
        id: "m1",
        role: "assistant",
        blocks: [tabToolResultBlock(""), tabToolResultBlock("tc-real")],
      },
    ];
    // The latest valid one wins; the empty-id block is skipped.
    expect(findLatestTabToolCallId(messages)).toBe("tc-real");
  });
});
