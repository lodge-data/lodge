import { useEffect, useRef, useState } from "react";

import { apiFetch } from "@/api/client";
import type { ChatMessage } from "@/hooks/useResearchStream";
import { chatMessagesFromApiMessages, type APIMessage } from "./ResearchViewModel";

export const WAITING_CHAT_POLL_MS = 4_000;

interface ChatRunStatus {
  active: boolean;
  /** Kind of background work whose end starts the next turn by itself. */
  waiting_for?: string | null;
}

/**
 * What an idle chat is waiting for, and live attachment once it carries on.
 *
 * A turn can end while work it started still runs. The server starts the next
 * turn when that work finishes, so an open chat keeps asking and joins the run
 * the moment it begins. ``undefined`` until the server has said which it is.
 */
export function useWaitingChat({
  conversationId,
  isStreaming,
  reattachToRun,
  setMessages,
}: {
  conversationId: string | null;
  isStreaming: boolean;
  reattachToRun: (conversationId: string) => Promise<boolean>;
  setMessages: (messages: ChatMessage[]) => void;
}): string | null | undefined {
  const [answer, setAnswer] = useState<{ chat: string; waitingFor: string | null }>();
  const reattach = useRef(reattachToRun);
  useEffect(() => {
    reattach.current = reattachToRun;
  }, [reattachToRun]);

  useEffect(() => {
    setAnswer(undefined);
    if (!conversationId || isStreaming) return;
    const setWaitingFor = (waitingFor: string | null) =>
      setAnswer({ chat: conversationId, waitingFor });
    let stopped = false;
    let wasWaiting = false;
    let timer: ReturnType<typeof globalThis.setTimeout> | undefined;

    const check = async () => {
      let status: ChatRunStatus;
      try {
        status = await apiFetch<ChatRunStatus>(
          `/research/stream/${conversationId}/active`,
        );
      } catch {
        // Unreachable for a moment: keep what is shown and ask again.
        if (stopped) return;
        if (wasWaiting) schedule();
        else setWaitingFor(null);
        return;
      }
      if (stopped) return;
      if (status.active) {
        // The loader attaches a chat it opens; join only a turn we saw coming.
        if (wasWaiting) void reattach.current(conversationId);
        else if (status.waiting_for) {
          // The turn that just ended is still closing, or the next one is already on.
          wasWaiting = true;
          setWaitingFor(status.waiting_for);
          schedule();
        } else setWaitingFor(null);
        return;
      }
      if (wasWaiting && !status.waiting_for) {
        // The next turn came and went between two checks: show what it said.
        const transcript = await apiFetch<APIMessage[]>(
          `/research/conversations/${conversationId}`,
        ).catch(() => null);
        if (stopped) return;
        if (transcript) setMessages(chatMessagesFromApiMessages(transcript));
      }
      wasWaiting = Boolean(status.waiting_for);
      setWaitingFor(status.waiting_for ?? null);
      if (wasWaiting) schedule();
    };
    const schedule = () => {
      timer = globalThis.setTimeout(() => void check(), WAITING_CHAT_POLL_MS);
    };

    void check();
    return () => {
      stopped = true;
      globalThis.clearTimeout(timer);
    };
  }, [conversationId, isStreaming, setMessages]);

  if (!conversationId || isStreaming) return null;
  return answer?.chat === conversationId ? answer.waitingFor : undefined;
}
