import { IconPlayerStop } from "@tabler/icons-react";
import { useEffect, useRef, useState } from "react";
import { toast } from "sonner";

import { CompactIconButton } from "@/components/ui/compact-icon-button";
import { Skeleton } from "@/components/ui/skeleton";
import { defineSourceText, useI18n } from "@/lib/i18n";
import { cancelModelRun, type ModelRun } from "./api";
import { fetchRunLog } from "./modelSourceApi";
import { runPercent, runStepText } from "./runPresentation";

const ACTIVE = new Set(["queued", "provisioning", "running", "cancelling"]);
const POLL_MS = 3000;

function metricText(value: number): string {
  return Number.isInteger(value) ? String(value) : value.toPrecision(4);
}

/** The newest evaluation or training run of the model, with what it printed. */
export function ModelRunConsole({
  runs,
  onRunChanged,
}: {
  runs: ModelRun[];
  onRunChanged: (run: ModelRun) => void;
}) {
  const { t: i18nT } = useI18n();
  const run = runs.find((row) => row.run_kind !== "batch_predict") ?? null;
  const [log, setLog] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [logError, setLogError] = useState<string | null>(null);
  const followOutput = useRef(true);
  const scroller = useRef<HTMLPreElement>(null);
  const active = run !== null && ACTIVE.has(run.status);
  const runId = run?.id ?? null;
  const status = run?.status ?? null;

  useEffect(() => {
    setLog(null);
    setLogError(null);
    followOutput.current = true;
    if (runId === null) return;
    let live = true;
    const load = async () => {
      try {
        const text = await fetchRunLog(runId);
        if (live) {
          setLog(text);
          setLogError(null);
        }
      } catch (reason) {
        if (live)
          setLogError(
            reason instanceof Error
              ? reason.message
              : defineSourceText("The run log could not be loaded"),
          );
      } finally {
        if (live) setLoading(false);
      }
    };
    setLoading(true);
    void load();
    if (!ACTIVE.has(status ?? "")) {
      return () => {
        live = false;
      };
    }
    const timer = window.setInterval(() => void load(), POLL_MS);
    return () => {
      live = false;
      window.clearInterval(timer);
    };
  }, [runId, status]);

  useEffect(() => {
    const node = scroller.current;
    if (node && followOutput.current) node.scrollTop = node.scrollHeight;
  }, [log]);

  if (run === null) {
    return (
      <p
        className="p-2 text-xs text-muted-foreground"
        data-testid="run-console-empty"
      >
        {i18nT("Run the source to see what it prints here.")}
      </p>
    );
  }

  const percent = runPercent(run);
  const metrics = Object.entries(run.result_summary?.metrics ?? {});

  async function cancel() {
    try {
      onRunChanged(await cancelModelRun(run!.id));
    } catch (error) {
      toast.error(
        error instanceof Error ? error.message : i18nT("Cancellation failed"),
      );
    }
  }

  return (
    <div className="flex h-full min-h-0 flex-col" data-testid="run-console">
      <div className="flex h-7 shrink-0 items-center gap-2 overflow-x-auto whitespace-nowrap border-b px-2 text-xs">
        <span className="font-medium capitalize">{run.run_kind}</span>
        {run.source_draft_revision ? (
          <span className="text-muted-foreground">
            {i18nT("source revision {value0}", {
              value0: run.source_draft_revision,
            })}
          </span>
        ) : null}
        <span
          className={
            run.status === "failed"
              ? "text-destructive"
              : run.status === "succeeded"
                ? "text-emerald-600 dark:text-emerald-400"
                : "text-muted-foreground"
          }
          data-testid="run-console-status"
        >
          {run.status}
        </span>
        <span className="min-w-0 flex-1 truncate text-muted-foreground">
          {i18nT(runStepText(run))}
          {percent !== null && active ? ` · ${Math.round(percent)}%` : ""}
        </span>
        {metrics.map(([name, value]) => (
          <span key={name} className="font-mono" title={name}>
            {name} {metricText(value)}
          </span>
        ))}
        {active && run.status !== "cancelling" ? (
          <CompactIconButton
            label={i18nT("Stop the run")}
            onClick={() => void cancel()}
          >
            <IconPlayerStop className="h-3.5 w-3.5" />
          </CompactIconButton>
        ) : null}
      </div>
      {run.terminal_error_message ? (
        <p className="max-h-24 shrink-0 overflow-auto whitespace-pre-wrap border-b px-2 py-1 text-xs text-destructive">
          {run.terminal_error_message}
        </p>
      ) : null}
      {logError ? (
        <p role="alert" className="shrink-0 px-2 py-1 text-xs text-destructive">
          {i18nT(logError)}
        </p>
      ) : null}
      {loading && log === null ? (
        <div className="space-y-1 p-2">
          <Skeleton className="h-3 w-2/3" />
          <Skeleton className="h-3 w-1/2" />
        </div>
      ) : (
        <pre
          ref={scroller}
          onScroll={(event) => {
            const node = event.currentTarget;
            followOutput.current =
              node.scrollHeight - node.scrollTop - node.clientHeight < 24;
          }}
          className="min-h-0 flex-1 overflow-auto whitespace-pre-wrap break-words p-2 font-mono text-caption leading-4"
          data-testid="run-console-log"
        >
          {log ?? i18nT("No output yet.")}
        </pre>
      )}
    </div>
  );
}
