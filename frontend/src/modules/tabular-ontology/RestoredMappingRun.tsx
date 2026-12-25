import { useEffect, useState, type ReactNode } from "react";
import { Button } from "@/components/ui/button";
import { useI18n } from "@/lib/i18n";
import {
  cancelTabularMaterializationRun,
  getTabularMaterializationRun,
  type TabularOntologyRun,
} from "./api";
import { isTerminal } from "./materializationProgress";

/** Reattach to existing work without scheduling a new materialization. */
export function RestoredMappingRun({
  runId,
  children,
  initialRun,
  showCompleted = false,
}: {
  runId: string;
  initialRun?: TabularOntologyRun;
  showCompleted?: boolean;
  children: (
    run: TabularOntologyRun,
    cancel: () => void,
    stopping: boolean,
  ) => ReactNode;
}) {
  const { t: i18nT } = useI18n();
  const [run, setRun] = useState<TabularOntologyRun | null>(initialRun ?? null);
  const [error, setError] = useState<{
    message: string;
    retryCancel: boolean;
  } | null>(null);
  const [retry, setRetry] = useState(0);
  const [stopping, setStopping] = useState(false);
  useEffect(() => {
    let disposed = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    async function refresh() {
      try {
        const value = await getTabularMaterializationRun(runId);
        if (disposed) return;
        setRun(value);
        setError(null);
        if (!isTerminal(value)) timer = setTimeout(refresh, 15_000);
      } catch (cause) {
        if (!disposed)
          setError({
            message:
              cause instanceof Error
                ? cause.message
                : i18nT("Failed to load run"),
            retryCancel: false,
          });
      }
    }
    void refresh();
    return () => {
      disposed = true;
      clearTimeout(timer);
    };
  }, [runId, retry, i18nT]);

  async function cancel() {
    if (!run || run.id !== runId || isTerminal(run) || stopping) return;
    setStopping(true);
    try {
      const updated = await cancelTabularMaterializationRun(runId);
      setRun(updated);
      setError(null);
    } catch (cause) {
      setStopping(false);
      setError({
        message:
          cause instanceof Error
            ? cause.message
            : i18nT("Failed to cancel materialization"),
        retryCancel: true,
      });
    }
  }
  return (
    <>
      {run?.id === runId &&
      (showCompleted ||
        !isTerminal(run) ||
        run.property_index?.status === "failed" ||
        run.property_index?.status === "cancelled")
        ? children(run, () => void cancel(), stopping)
        : null}
      {error ? (
        <div role="alert" className="w-full text-xs text-destructive">
          {error.message}
          <Button
            size="xs"
            variant="ghost"
            disabled={stopping}
            onClick={() =>
              error.retryCancel ? void cancel() : setRetry((value) => value + 1)
            }
          >
            {i18nT("Retry")}
          </Button>
        </div>
      ) : null}
    </>
  );
}
