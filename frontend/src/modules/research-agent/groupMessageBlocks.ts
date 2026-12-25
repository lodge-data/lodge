import type { ContentBlock } from "@/hooks/useResearchStream";

export type MessageBlockGroup = {
  kind: "work" | "prose";
  blocks: { block: ContentBlock; index: number }[];
  toolCallCount: number;
};

/** Partition an assistant message's blocks into prose and work groups.
 *
 *  Tool starts/results belong to work groups. Assistant text, thinking, and
 *  errors stay as prose so streamed narration renders in the main transcript
 *  both live and after reload. That keeps refresh from reclassifying text into
 *  or out of a tool collapse. Pending starts also surface via
 *  `hasPendingToolStart` so the streaming spinner can show. */
export function groupMessageBlocks(
  blocks: ContentBlock[],
  isStreaming = false,
): {
  groups: MessageBlockGroup[];
  toolInputByCallId: Map<string, Record<string, unknown>>;
  hasPendingToolStart: boolean;
} {
  void isStreaming;
  const completedToolCallIds = new Set<string>();
  for (const b of blocks) {
    if (b.type === "tool_result") completedToolCallIds.add(b.toolCallId);
  }

  const toolInputByCallId = new Map<string, Record<string, unknown>>();
  let hasPendingToolStart = false;
  for (let i = 0; i < blocks.length; i++) {
    const b = blocks[i];
    if (b.type === "tool_start") {
      toolInputByCallId.set(b.toolCallId, b.input);
      if (!completedToolCallIds.has(b.toolCallId)) hasPendingToolStart = true;
    }
  }

  const groups: MessageBlockGroup[] = [];
  const pushTo = (
    kind: "work" | "prose",
    block: ContentBlock,
    index: number,
  ) => {
    const last = groups[groups.length - 1];
    const isTool = block.type === "tool_result";
    if (last && last.kind === kind) {
      last.blocks.push({ block, index });
      if (isTool) last.toolCallCount++;
    } else {
      groups.push({
        kind,
        blocks: [{ block, index }],
        toolCallCount: isTool ? 1 : 0,
      });
    }
  };

  for (let i = 0; i < blocks.length; i++) {
    const block = blocks[i];
    if (
      block.type === "tool_start" ||
      block.type === "tool_result" ||
      // Live progress markers and compaction chips belong to the work
      // timeline, not the prose flow -- a trailing phase marker must never
      // split the activity group it describes.
      block.type === "phase" ||
      block.type === "tool_pending" ||
      block.type === "compact"
    ) {
      pushTo("work", block, i);
    } else {
      pushTo("prose", block, i);
    }
  }

  return { groups, toolInputByCallId, hasPendingToolStart };
}
