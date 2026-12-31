/** Marks a chat another page just started, so the chat page opens on the chat
 * and not on the Library it shows over an older one. */
export const begunChatState = (conversationId: string) => ({ begunChat: conversationId });

export function begunChatOf(state: unknown): string | null {
  const id = (state as { begunChat?: unknown } | null)?.begunChat;
  return typeof id === "string" ? id : null;
}

/** Chats the person is following in this page. The chat view remounts when the
 *  agent switches branch, and the Library must not then open over them. */
const followedChats = new Set<string>();

export function followChat(conversationId: string): void {
  followedChats.add(conversationId);
}

export const isFollowedChat = (conversationId: string | null) =>
  conversationId !== null && followedChats.has(conversationId);
