import type { ChatMessage } from "./useResearchStream";
import {
  describeCaughtStreamError,
  type StreamErrorKind,
} from "@/modules/research-agent/streamErrorModel";

/** The thread after the server refused a turn before it saved the question.
 *
 *  Dropping the question silently looked like the chat was broken (a
 *  workspace with no AI connected is refused this way on every send). The
 *  question stays, marked ``unsent`` so a retry resends it instead of
 *  rewinding a conversation the server never stored it in, and the answer
 *  becomes the error card for the refusal: AI settings when no AI is
 *  connected, a retry otherwise. */
export function settleRefusedTurn(
  messages: ChatMessage[],
  turn: { userId: string; assistantId: string },
  refusal: { message: string; detail: string | null; kind: StreamErrorKind },
): ChatMessage[] {
  return messages.map((message) => {
    if (message.id === turn.userId) return { ...message, unsent: true };
    if (message.id !== turn.assistantId) return message;
    return {
      ...message,
      blocks: [{ type: "error", ...refusal, autoRetry: false }],
    };
  });
}

/** The thread after a stored turn failed mid-stream: its partial progress
 *  stays and an error card is appended. Only rate limits arm auto-retry, since
 *  retrying into a dead network every 60s would just stack failures. */
export function appendStreamFailure(
  messages: ChatMessage[],
  assistantId: string,
  err: unknown,
): ChatMessage[] {
  const failure = err instanceof Error ? err : new Error(String(err));
  const { message, detail, kind } = describeCaughtStreamError(failure);
  return messages.map((m) =>
    m.id === assistantId
      ? {
          ...m,
          blocks: [
            ...m.blocks,
            { type: "error", message, detail, kind, autoRetry: kind === "rate_limit" },
          ],
        }
      : m,
  );
}
