import { useCallback, useEffect, useState } from "react";

import { fetchPendingInputRequests } from "@/modules/setup/api";

const POLL_MS = 2_000;

/** How many questions this chat's AI is waiting on. Other chats in the project
 * have their own, and those are not what this page is waiting for. */
export function useChatQuestions(projectId: string, chat: string | null, live: boolean) {
  const [count, setCount] = useState(0);
  const load = useCallback(
    (signal?: AbortSignal) => {
      if (!chat) return;
      fetchPendingInputRequests(projectId, signal)
        .then((rows) => {
          if (!signal?.aborted) setCount(rows.filter((row) => row.conversation_id === chat).length);
        })
        .catch(() => undefined);
    },
    [chat, projectId],
  );
  useEffect(() => {
    setCount(0);
    if (!live || !chat) return;
    const controller = new AbortController();
    load(controller.signal);
    const timer = window.setInterval(() => !document.hidden && load(controller.signal), POLL_MS);
    return () => {
      controller.abort();
      window.clearInterval(timer);
    };
  }, [chat, live, load]);
  return { count, reload: load };
}
