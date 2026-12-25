import type { ContentBlock } from "@/hooks/useResearchStream";

/**
 * Live text streaming reconciliation for the research SSE protocol.
 *
 * The server emits incremental `text_delta` events while the model
 * generates, then one `text_final` event carrying the full validated
 * turn text. Deltas accumulate into a single active text block (a tool
 * event closes the block, leaving it behind as narration); the final
 * replaces whatever the active block accumulated so repair-path
 * divergence (malformed-text repair, continuation nudges) is absorbed.
 */
export type ActiveTextBlock = Extract<ContentBlock, { type: "text" }>;

/**
 * Append an incremental text delta to the active text block, creating
 * the block if the segment just started. Returns the active block so
 * the caller can track it across events.
 */
export function appendStreamTextDelta(
  blocks: ContentBlock[],
  activeTextBlock: ActiveTextBlock | null,
  text: string,
): ActiveTextBlock | null {
  if (!text) return activeTextBlock;
  if (!activeTextBlock) {
    activeTextBlock = { type: "text", text: "" };
    blocks.push(activeTextBlock);
  }
  activeTextBlock.text += text;
  return activeTextBlock;
}

/**
 * Reconcile the validated final turn text against the streamed deltas:
 * replace the active block's accumulated text with the final text,
 * remove the block entirely when the final is empty (stale streamed
 * deltas from a discarded attempt), or append a fresh block when no
 * deltas streamed for this segment (e.g. synthesized circuit-breaker
 * finals).
 */
export function reconcileStreamTextFinal(
  blocks: ContentBlock[],
  activeTextBlock: ActiveTextBlock | null,
  finalText: string,
): void {
  if (activeTextBlock) {
    if (finalText) {
      activeTextBlock.text = finalText;
    } else {
      const index = blocks.indexOf(activeTextBlock);
      if (index !== -1) blocks.splice(index, 1);
    }
    return;
  }
  if (finalText) {
    blocks.push({ type: "text", text: finalText });
  }
}
