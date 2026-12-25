import { useEffect } from "react";

import { getApiEnvironmentContext } from "@/api/client";
import { registerActiveProjectAgentRun } from "./activeProjectAgentRun";

export function useActiveProjectAgentRun({
  conversationId,
  isStreaming,
  projectId,
  stopResearch,
}: {
  conversationId: string | null;
  isStreaming: boolean;
  projectId: string | null;
  stopResearch: () => Promise<void>;
}): void {
  useEffect(() => {
    if (!isStreaming || !projectId) return;
    const environmentContext = getApiEnvironmentContext();
    return registerActiveProjectAgentRun({
      projectId,
      environmentId:
        environmentContext?.projectId === projectId
          ? environmentContext.environmentId
          : null,
      conversationId,
      requestStop: stopResearch,
    });
  }, [conversationId, isStreaming, projectId, stopResearch]);
}
