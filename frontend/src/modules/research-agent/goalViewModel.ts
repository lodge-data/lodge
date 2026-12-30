import type { ContentBlock } from "@/hooks/useResearchStream";
import { defineText } from "@/lib/i18n";

export const CHAT_SLASH_COMMANDS = [
  {
    command: "/clear",
    label: defineText("Clear chat context"),
    description: defineText("Reset this chat transcript and checklist."),
  },
] as const;

export function goalStatusBlock(
  goal: Record<string, unknown>,
): Extract<ContentBlock, { type: "goal_status" }> {
  return {
    type: "goal_status",
    objective: typeof goal.objective === "string" ? goal.objective : "",
    status: typeof goal.status === "string" ? goal.status : "active",
    progress:
      typeof goal.progress_message === "string" ? goal.progress_message : null,
    tokensUsed: typeof goal.tokens_used === "number" ? goal.tokens_used : 0,
    tokenBudget:
      typeof goal.token_budget === "number" ? goal.token_budget : null,
    continuationCount:
      typeof goal.continuation_count === "number" ? goal.continuation_count : 0,
  };
}
