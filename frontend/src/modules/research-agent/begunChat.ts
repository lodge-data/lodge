/** Marks a chat another page just started, so the chat page opens on the chat
 * and not on the Library it shows over an older one. */
export const begunChatState = (conversationId: string) => ({ begunChat: conversationId });

export function begunChatOf(state: unknown): string | null {
  const id = (state as { begunChat?: unknown } | null)?.begunChat;
  return typeof id === "string" ? id : null;
}
