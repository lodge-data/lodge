import type { ChatMessage, ContentBlock } from "@/hooks/useResearchStream";
import {
  activityDisplayName,
  humanizeToolName,
  isActivityBookkeepingTool,
  summarizeActivityWork,
  type ActivityWorkSummary,
} from "@/modules/agent-activity/AgentActivityModel";
import { defineSourceText, sourceText } from "@/lib/i18n";
import type { LocalizedText } from "@/lib/i18n";

export { humanizeToolName };

export type AgentStatusSummary = {
  label: LocalizedText;
  detail: LocalizedText | null;
  phase:
    | "thinking"
    | "inspect"
    | "change"
    | "retry"
    | "respond"
    | "draft"
    | "compact"
    | "waiting";
  tool: string | null;
};

export function humanizeLiveToolName(name: string): string {
  return humanizeToolName(name)
    .replace(/^Checked /, "Checking ")
    .replace(/^Searched /, "Searching ")
    .replace(/^Read /, "Reading ")
    .replace(/^Updated /, "Updating ")
    .replace(/^Edited /, "Editing ");
}

function pendingToolStatus(
  tool: string,
  input?: Record<string, unknown>,
): AgentStatusSummary {
  const label = activityDisplayName(tool, input, humanizeLiveToolName);
  if (tool.startsWith("query_") || tool.startsWith("search_")) {
    return {
      label,
      detail: defineSourceText("Reading current state · no changes saved yet"),
      phase: "inspect",
      tool,
    };
  }
  if (
    tool.startsWith("control_") ||
    tool.startsWith("build_") ||
    tool.startsWith("materialize_")
  ) {
    return {
      label,
      detail: defineSourceText(
        "Saving changes · the canvas updates after the save completes",
      ),
      phase: "change",
      tool,
    };
  }
  return { label, detail: null, phase: "respond", tool };
}

export function describeAgentStatusAtElapsed(
  status: AgentStatusSummary,
  elapsedSeconds: number,
): AgentStatusSummary {
  if (elapsedSeconds < 45) return status;
  if (status.phase === "draft") {
    // The chars counter in ``detail`` is the live progress signal — keep it.
    return {
      ...status,
      label: sourceText(status.label).startsWith("Still ")
        ? status.label
        : defineSourceText("Still {value0}", {
            value0: sourceText(status.label).toLowerCase(),
          }),
    };
  }
  if (status.phase === "compact") {
    return {
      ...status,
      label: defineSourceText("Still compacting context"),
    };
  }
  if (status.phase === "inspect") {
    return {
      ...status,
      label: defineSourceText("Still {value0}", {
        value0: sourceText(status.label).toLowerCase(),
      }),
      detail: defineSourceText(
        "No changes have been saved. Stop and retry if this does not finish.",
      ),
    };
  }
  if (status.phase === "change") {
    return {
      ...status,
      label: defineSourceText("Still {value0}", {
        value0: sourceText(status.label).toLowerCase(),
      }),
      detail: defineSourceText(
        "The save has not completed. Do not assume the canvas changed.",
      ),
    };
  }
  return {
    ...status,
    label:
      sourceText(status.label) === "Thinking"
        ? defineSourceText("Still thinking")
        : status.label,
    detail:
      status.detail ?? defineSourceText("This is taking longer than expected."),
  };
}

export function getLatestLiveAgentStatus(
  messages: ChatMessage[],
  isStreaming: boolean,
): AgentStatusSummary | null {
  if (!isStreaming) return null;
  const assistant = [...messages]
    .reverse()
    .find((message) => message.role === "assistant");
  return getLiveAgentStatusFromBlocks(assistant?.blocks ?? [], true);
}

/**
 * Derive the collapsed work-group summary (step/error/attention counts and
 * the last meaningful action label) from a group's content blocks. Steps are
 * completed tool calls — the same definition `groupMessageBlocks` uses for
 * its `toolCallCount`.
 */
export function summarizeWorkGroupBlocks(
  blocks: ContentBlock[],
): ActivityWorkSummary {
  const inputs = new Map(
    blocks.flatMap((block) =>
      block.type === "tool_start"
        ? [[block.toolCallId, block.input] as const]
        : [],
    ),
  );
  const steps = blocks.flatMap((block) =>
    block.type === "tool_result"
      ? [
          {
            tool: block.tool,
            input: inputs.get(block.toolCallId),
            result: block.result,
            isError: block.isError,
          },
        ]
      : [],
  );
  return summarizeActivityWork(steps, humanizeToolName);
}

/**
 * Pull the most recent render's page images out of an assistant message's
 * blocks. A verify/render tool surfaces its rendered pages under
 * `page_previews` (a list of `data:image/*` URLs). Only the latest render is
 * returned, matching what the backend persists (older renders collapse to a
 * count), so the strip shows the same thing live and on reload.
 */
export function latestPagePreviews(blocks: ContentBlock[]): string[] {
  for (let i = blocks.length - 1; i >= 0; i--) {
    const block = blocks[i];
    if (block.type !== "tool_result") continue;
    const raw = (block.result as Record<string, unknown>).page_previews;
    if (Array.isArray(raw)) {
      const urls = raw.filter(
        (u): u is string =>
          typeof u === "string" && u.startsWith("data:image/"),
      );
      if (urls.length > 0) return urls;
    }
  }
  return [];
}

export function getLiveAgentStatusFromBlocks(
  blocks: ContentBlock[],
  isStreaming: boolean,
): AgentStatusSummary | null {
  if (!isStreaming) return null;
  const latestToolStartById = new Map<
    string,
    Extract<ContentBlock, { type: "tool_start" }>
  >();
  const completedToolIds = new Set<string>();
  let latestResult: Extract<ContentBlock, { type: "tool_result" }> | null =
    null;
  for (const block of blocks) {
    if (block.type === "tool_start" && !isActivityBookkeepingTool(block.tool))
      latestToolStartById.set(block.toolCallId, block);
    if (
      block.type === "tool_result" &&
      !isActivityBookkeepingTool(block.tool)
    ) {
      completedToolIds.add(block.toolCallId);
      latestResult = block;
    }
  }
  const pendingTool = [...latestToolStartById.values()]
    .reverse()
    .find((block) => !completedToolIds.has(block.toolCallId));
  if (pendingTool) {
    return pendingToolStatus(pendingTool.tool, pendingTool.input);
  }
  const hasBookkeepingToolActivity = blocks.some(
    (block) =>
      (block.type === "tool_start" ||
        block.type === "tool_result" ||
        block.type === "tool_pending") &&
      isActivityBookkeepingTool(block.tool),
  );
  const hasOperatorFacingToolActivity = blocks.some(
    (block) =>
      (block.type === "tool_start" ||
        block.type === "tool_result" ||
        block.type === "tool_pending") &&
      !isActivityBookkeepingTool(block.tool),
  );
  if (hasBookkeepingToolActivity && !hasOperatorFacingToolActivity) {
    return null;
  }
  // Live-only trailing markers: the model is mid-draft on a tool payload,
  // compacting context, or waiting on its next response. These fill the
  // stretches that used to render as a generic "Preparing next step".
  const trailing = blocks[blocks.length - 1];
  if (trailing?.type === "tool_pending") {
    if (isActivityBookkeepingTool(trailing.tool)) return null;
    return {
      label: defineSourceText("Drafting {value0}", {
        value0: humanizeToolName(trailing.tool).toLowerCase(),
      }),
      detail:
        trailing.chars > 0
          ? defineSourceText("{value0}k characters written so far", {
              value0: (trailing.chars / 1000).toFixed(1),
            })
          : defineSourceText("Writing the change payload"),
      phase: "draft",
      tool: trailing.tool,
    };
  }
  if (trailing?.type === "phase") {
    if (trailing.phase === "compacting") {
      return {
        label: defineSourceText("Compacting context"),
        detail: defineSourceText(
          "Compressing earlier steps so the run can keep working",
        ),
        phase: "compact",
        tool: null,
      };
    }
    if (trailing.phase === "waiting") {
      return {
        label: defineSourceText("The AI service is having trouble"),
        detail: defineSourceText(
          "Trying again. Everything done so far is saved.",
        ),
        phase: "waiting",
        tool: null,
      };
    }
    return {
      label: defineSourceText("Thinking"),
      detail: null,
      phase: "thinking",
      tool: null,
    };
  }
  if (latestResult) {
    const retrying =
      latestResult.isError && latestResult.result.retryable === true;
    return {
      label: latestResult.isError
        ? retrying
          ? defineSourceText("Retrying")
          : defineSourceText("Fix needed")
        : defineSourceText("Preparing next step"),
      detail: defineSourceText("{value0} {value1}", {
        value0: humanizeToolName(latestResult.tool),
        value1: latestResult.isError
          ? defineSourceText("failed")
          : defineSourceText("finished"),
      }),
      phase: latestResult.isError ? "retry" : "respond",
      tool: latestResult.tool,
    };
  }
  return {
    label:
      blocks.length === 0
        ? defineSourceText("Thinking")
        : defineSourceText("Writing"),
    detail: null,
    phase: blocks.length === 0 ? "thinking" : "respond",
    tool: null,
  };
}
