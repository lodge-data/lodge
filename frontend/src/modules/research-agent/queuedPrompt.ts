import { subscribeAuthBoundary } from "@/lib/authBoundary";
import { createClientId } from "@/lib/clientId";
import type { ChatAttachmentView } from "./ChatAttachmentCard";
import type { QueuedPrompt } from "./ResearchViewModel";

export function queuedPromptFromText(
  text: string,
  conversationId: string,
  attachments: ChatAttachmentView[] = [],
): QueuedPrompt {
  return {
    id: createClientId(),
    conversationId,
    question: text,
    displayText: text,
    attachments,
  };
}

/** Messages still waiting when their chat left the screen, by conversation.
 *  The agent switching branch remounts the chat, which must not drop them. */
const waiting = new Map<string, QueuedPrompt[]>();
subscribeAuthBoundary(() => waiting.clear());

export function keepQueuedPrompts(prompts: readonly QueuedPrompt[]): void {
  for (const prompt of prompts) {
    const kept = waiting.get(prompt.conversationId) ?? [];
    if (kept.some((item) => item.id === prompt.id)) continue;
    waiting.set(prompt.conversationId, [...kept, prompt]);
  }
}

/** Hands back a conversation's waiting messages, once. */
export function takeQueuedPrompts(conversationId: string): QueuedPrompt[] {
  const kept = waiting.get(conversationId) ?? [];
  waiting.delete(conversationId);
  return kept;
}
