import type { ChatMessage, ContentBlock } from "@/hooks/useResearchStream";

/** Concatenate every text block of a message into one string.
 *  Used by Retry / Edit to resend the same content the user sees. */
export function extractUserText(msg: ChatMessage): string {
  return msg.blocks
    .filter(
      (b): b is Extract<ContentBlock, { type: "text" }> => b.type === "text",
    )
    .map((b) => b.text)
    .join("");
}

/** Concatenate all rendered text from an assistant message so Copy
 *  gives the user the prose they see, not the raw blocks or tool
 *  traces. */
export function extractAssistantText(msg: ChatMessage): string {
  return msg.blocks
    .filter(
      (b): b is Extract<ContentBlock, { type: "text" }> => b.type === "text",
    )
    .map((b) => b.text)
    .join("\n\n")
    .trim();
}

/** Strip the auto-retry flag from every error block. Used when a
 *  replay attempt fails and the stripped messages are restored --
 *  re-arming the countdown on the restored card would loop retries
 *  against a failing endpoint. */
export function disarmAutoRetry(messages: ChatMessage[]): ChatMessage[] {
  return messages.map((msg) =>
    msg.blocks.some((b) => b.type === "error" && b.autoRetry)
      ? {
          ...msg,
          blocks: msg.blocks.map((b) =>
            b.type === "error" && b.autoRetry ? { ...b, autoRetry: false } : b,
          ),
        }
      : msg,
  );
}
