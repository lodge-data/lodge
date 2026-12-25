import { useEffect, useState } from "react";
import { fetchPipelineOutputJsonRows } from "./managedPipelineRunsApi";
import { isRecord } from "./pipelineOutputPreviews";
import { defineSourceText } from "@/lib/i18n";

export function usePipelineOutputRows(
  open: boolean,
  needsHydration: boolean | null,
  downloadRunId: string | null,
  downloadNodeKey: string | null,
  downloadOutputIndex: number | null,
  hydrationKey: string,
) {
  const [hydration, setHydration] = useState<{
    key: string;
    rows: Array<Record<string, unknown>> | null;
    error: string | null;
  } | null>(null);
  useEffect(() => {
    let cancelled = false;
    if (
      !open ||
      downloadRunId === null ||
      downloadNodeKey === null ||
      downloadOutputIndex === null ||
      !needsHydration
    ) {
      return () => {
        cancelled = true;
      };
    }
    const currentKey = hydrationKey;
    fetchPipelineOutputJsonRows(
      downloadRunId,
      downloadNodeKey,
      downloadOutputIndex,
    )
      .then((nextRows) => {
        if (cancelled) return;
        if (!Array.isArray(nextRows)) {
          throw new Error(
            defineSourceText(
              "This output did not return table rows. Refresh the workflow and open the output again.",
            ),
          );
        }
        setHydration({
          key: currentKey,
          rows: nextRows.filter(isRecord),
          error: null,
        });
      })
      .catch((err) => {
        if (cancelled) return;
        setHydration({
          key: currentKey,
          rows: null,
          error:
            err instanceof Error
              ? err.message
              : defineSourceText("Failed to load output rows"),
        });
      });
    return () => {
      cancelled = true;
    };
  }, [
    downloadNodeKey,
    downloadOutputIndex,
    downloadRunId,
    hydrationKey,
    needsHydration,
    open,
  ]);

  return hydration;
}
