import { useEffect, useRef } from "react";
import { apiReadScope } from "@/api/readScope";
import { NETWORK_PREPARATION_EVENT, type NetworkPreparation } from "@/api/networkPreparation";

/** Drop previously admitted graph data when a new admission needs preparation. */
export function useNetworkPreparationReset(projectId: string | null, reset: (signal?: AbortSignal | null) => void) {
  const cleared = useRef<string | null>(null);
  useEffect(() => {
    const changed = (event: Event) => {
      const next = (event as CustomEvent<NetworkPreparation>).detail;
      if (!next.path?.split("?")[0].endsWith("/graph")) return;
      if (next.projectId === projectId && next.scope === apiReadScope() &&
          (next.request.status === "queued" || next.request.status === "running")) {
        const identity = `${next.scope}:${next.projectId}:${next.request.id}`;
        if (cleared.current === identity) return;
        cleared.current = identity;
        reset(next.signal);
      }
    };
    window.addEventListener(NETWORK_PREPARATION_EVENT, changed);
    return () => window.removeEventListener(NETWORK_PREPARATION_EVENT, changed);
  }, [projectId, reset]);
}
