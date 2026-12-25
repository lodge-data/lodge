import { useEffect, useState } from "react";
import { X } from "lucide-react";
import { apiFetch, BASE_URL } from "@/api/client";
import { apiReadScope } from "@/api/readScope";
import {
  NETWORK_PREPARATION_EVENT,
  type NetworkPreparation,
} from "@/api/networkPreparation";
import { Button } from "@/components/ui/button";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { useI18n } from "@/lib/i18n";

export function NetworkAnalysisProgress({ projectId }: { projectId: string | null }) {
  const { t } = useI18n();
  const [active, setActive] = useState<NetworkPreparation | null>(null);
  const [cancelling, setCancelling] = useState(false);
  const [error, setError] = useState(false);
  useEffect(() => {
    setActive(null);
    const changed = (event: Event) => {
      const next = (event as CustomEvent<NetworkPreparation>).detail;
      if (next.projectId !== projectId || next.scope !== apiReadScope()) return;
      setActive(next.request.status === "queued" || next.request.status === "running" ? next : null);
      setCancelling(Boolean(next.request.cancel_requested_at));
      setError(false);
    };
    window.addEventListener(NETWORK_PREPARATION_EVENT, changed);
    return () => window.removeEventListener(NETWORK_PREPARATION_EVENT, changed);
  }, [projectId]);
  if (!active || active.scope !== apiReadScope()) return null;
  const cancel = async () => {
    setCancelling(true);
    try {
      const path = `${active.statusPath ?? `/network/graph/binary/artifact-requests/${active.request.id}`}/cancel`;
      if (path.startsWith("/embeds/")) {
        const response = await fetch(`${BASE_URL}${path}`, { method: "POST" });
        if (!response.ok) throw new Error("Cancellation failed");
      } else {
        await apiFetch(path, { method: "POST" });
      }
    } catch {
      setCancelling(false);
      setError(true);
    }
  };
  const stage = active.request.stage;
  const message = error ? t("Could not cancel analysis")
    : cancelling ? t("Cancelling analysis")
    : stage === "saving_analysis" ? t("Saving analysis")
    : stage === "graph_communities" ? t("Grouping records")
    : stage === "graph_pagerank" || stage === "graph_betweenness" ? t("Calculating relevance")
    : t("Analyzing connections");
  return (
    <div className="absolute inset-x-2 bottom-2 z-30 flex items-center gap-2 border bg-background px-2 py-1 text-xs" role="status">
      <span className="min-w-0 flex-1 truncate">{message}</span>
      {active.request.rows_total ? (
        <span className="tabular-nums text-muted-foreground">
          {active.request.rows_processed ?? 0}/{active.request.rows_total}
        </span>
      ) : null}
      <Tooltip>
        <TooltipTrigger asChild>
          <Button size="icon" variant="ghost" className="h-6 w-6" aria-label={t("Cancel analysis")} disabled={cancelling} onClick={() => void cancel()}>
            <X className="h-3 w-3" />
          </Button>
        </TooltipTrigger>
        <TooltipContent>{t("Cancel analysis")}</TooltipContent>
      </Tooltip>
    </div>
  );
}
