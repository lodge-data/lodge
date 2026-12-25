import { useCallback, useEffect, useState } from "react";

import { extractErrorMessage } from "@/api/response";
import { useAdminCan } from "@/hooks/useAdminAccess";
import { useIsSystemAdmin } from "@/hooks/useIsSystemAdmin";
import { useI18n } from "@/lib/i18n";
import { getAISetup, type AISetupStatus } from "./aiSetupApi";

/** The workspace's AI connection, for people who may read AI settings.
 *  ``status`` is ``null`` while loading, when the person may not read it,
 *  or when the read fails (``error`` then says why); callers show no AI
 *  prompt rather than a wrong one. */
export function useWorkspaceAI(): {
  status: AISetupStatus | null;
  setStatus: (status: AISetupStatus) => void;
  error: string | null;
  connected: boolean;
  needsConnection: boolean;
} {
  const { t: i18nT } = useI18n();
  const { can } = useAdminCan();
  // A Lodge operator belongs to no workspace and has no AI of its own here.
  const isSystemAdmin = useIsSystemAdmin();
  const readable = can("tenant.settings.read") && !isSystemAdmin;
  const [status, setStatus] = useState<AISetupStatus | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(
    async (isCurrent: () => boolean) => {
      if (!readable) return;
      try {
        const next = await getAISetup();
        if (!isCurrent()) return;
        setStatus(next);
        setError(null);
      } catch (failure) {
        if (!isCurrent()) return;
        setStatus(null);
        setError(extractErrorMessage(failure, i18nT("Could not load AI settings.")));
      }
    },
    [i18nT, readable],
  );

  useEffect(() => {
    let current = true;
    void load(() => current);
    return () => {
      current = false;
    };
  }, [load]);

  const connected = !!status?.agent.connected && !!status?.embedding.connected;
  const needsConnection = !!status?.customer_only && !connected;
  return { status, setStatus, error, connected, needsConnection };
}
