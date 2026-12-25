import { useCallback } from "react";
import { toast } from "sonner";
import { useI18n } from "@/lib/i18n";

export function useResearchStopControl(
  stopResearch: () => Promise<void>,
): () => void {
  const { t: i18nT } = useI18n();
  return useCallback(() => {
    void stopResearch().catch((error: unknown) => {
      toast.error(
        error instanceof Error
          ? error.message
          : i18nT("Could not stop the agent"),
      );
    });
  }, [i18nT, stopResearch]);
}
