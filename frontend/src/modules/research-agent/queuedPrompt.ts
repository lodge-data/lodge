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
const listeners = new Set<(conversationId: string) => void>();

/** Hears of messages kept after their chat was already back on screen, such as
 *  one whose file was still uploading when the chat remounted. */
export function onQueuedPromptKept(listener: (conversationId: string) => void): () => void {
  listeners.add(listener);
  return () => void listeners.delete(listener);
}

export function keepQueuedPrompts(prompts: readonly QueuedPrompt[]): void {
  for (const prompt of prompts) {
    const kept = waiting.get(prompt.conversationId) ?? [];
    if (kept.some((item) => item.id === prompt.id)) continue;
    waiting.set(prompt.conversationId, [...kept, prompt]);
    for (const listener of [...listeners]) listener(prompt.conversationId);
  }
}

/** Hands back a conversation's waiting messages, once. */
export function takeQueuedPrompts(conversationId: string): QueuedPrompt[] {
  const kept = waiting.get(conversationId) ?? [];
  waiting.delete(conversationId);
  return kept;
}
