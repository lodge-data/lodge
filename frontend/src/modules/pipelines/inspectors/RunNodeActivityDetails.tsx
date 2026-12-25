import { useMemo, useState } from "react";

import {
  RUN_TERMINAL_STATUSES,
  type ManagedPipelineRunNodeRead,
} from "../api";
import {
  isOperatorVisiblePipelineOutput,
  outputAssetLabel,
} from "../managedPipelineUi";
import {
  PipelineOutputPreviewDialog,
  PipelineOutputPreviewList,
  type TestOutputPreview,
} from "../PipelineOutputPreviewDialog";
import {
  isLiveRunNode,
  markLive,
  previewablePipelineOutput,
} from "../pipelineOutputPreviews";
import { useI18n } from "@/lib/i18n";
import { safeErrorMessage } from "@/lib/errorDisplay";
import { formatEventMessage, formatTime } from "../pipelineRunEventText";
import { useRunEvents, type RunEventsState } from "../useRunEvents";
import { LoadEarlierRunEvents } from "../PipelineRunEventLog";

export function RunNodeActivityDetails({
  runNode,
  projectId,
  defaultOpen,
  runEvents,
}: {
  runNode: ManagedPipelineRunNodeRead;
  projectId?: string;
  defaultOpen?: boolean;
  /** The run's events when the caller already reads them; otherwise this
   *  component reads them itself. */
  runEvents?: RunEventsState;
}) {
  const { t: i18nT } = useI18n();
  const [selectedPreview, setSelectedPreview] =
    useState<TestOutputPreview | null>(null);
  const terminal = RUN_TERMINAL_STATUSES.has(runNode.status);
  const ownEvents = useRunEvents(runNode.run_id, {
    terminal,
    limit: 500,
    intervalMs: 1500,
    enabled: runEvents === undefined,
    nodeKey: runNode.node_key,
  });
  const activeEvents = runEvents ?? ownEvents;
  const { events, error } = activeEvents;

  const nodeEvents = useMemo(
    () => (events ?? []).filter((event) => event.node_key === runNode.node_key),
    [events, runNode.node_key],
  );

  return (
    <details
      className="mt-3 rounded border border-border bg-background/60"
      open={defaultOpen ?? (!terminal || runNode.status === "failed")}
    >
      <summary className="cursor-pointer px-3 py-2 text-caption font-medium text-muted-foreground underline-offset-2 hover:underline">
        {i18nT("Raw run log")}
      </summary>
      <div className="max-h-60 overflow-y-auto border-t border-border p-2 text-xs">
        {runNode.output_assets.length > 0 ? (
          <RunNodeOutputPreviews
            runNode={runNode}
            projectId={projectId}
            onOpenPreview={setSelectedPreview}
          />
        ) : null}
        {error && (
          <div className="rounded border border-destructive/40 bg-destructive/5 px-3 py-2 text-destructive">
            {error}
          </div>
        )}
        <LoadEarlierRunEvents runEvents={activeEvents} />
        {!error && events !== null && nodeEvents.length === 0 && (
          <div className="px-1 py-1 text-muted-foreground">
            {i18nT("No run events have been recorded for this step yet.")}
          </div>
        )}
        {!error &&
          nodeEvents.map((event) => (
            <div
              key={event.id}
              className="grid grid-cols-[5.25rem_1fr] gap-x-3 border-b border-border/60 px-1 py-1.5 last:border-b-0"
            >
              <span className="font-mono text-caption text-muted-foreground">
                {formatTime(event.emitted_at)}
              </span>
              <div className="min-w-0">
                <div
                  className={
                    event.kind.endsWith(".failed") ? "text-destructive" : ""
                  }
                >
                  <span className="font-mono text-caption font-medium text-primary">
                    {event.node_key ?? i18nT("pipeline")}
                  </span>{" "}
                  {formatEventMessage(event)}
                </div>
                {Object.keys(event.payload ?? {}).length > 0 && (
                  <details className="mt-1">
                    <summary className="cursor-pointer text-caption text-muted-foreground underline-offset-2 hover:underline">
                      {i18nT("Details")}
                    </summary>
                    <pre className="mt-1 max-h-32 overflow-auto rounded border border-border bg-muted/30 p-2 text-caption leading-relaxed text-foreground">
                      {JSON.stringify(
                        event.payload,
                        (key, value: unknown) =>
                          /^(traceback|stack|stack_?trace)$/i.test(key)
                            ? undefined
                            : typeof value === "string"
                              ? safeErrorMessage(value)
                              : value,
                        2,
                      )}
                    </pre>
                  </details>
                )}
              </div>
            </div>
          ))}
      </div>
      <PipelineOutputPreviewDialog
        output={selectedPreview}
        open={selectedPreview !== null}
        onOpenChange={(open) => {
          if (!open) setSelectedPreview(null);
        }}
      />
    </details>
  );
}

function RunNodeOutputPreviews({
  runNode,
  projectId,
  onOpenPreview,
}: {
  runNode: ManagedPipelineRunNodeRead;
  projectId?: string;
  onOpenPreview: (output: TestOutputPreview) => void;
}) {
  const { t: i18nT } = useI18n();
  const visibleOutputs = runNode.output_assets.filter(
    isOperatorVisiblePipelineOutput,
  );
  if (visibleOutputs.length === 0) return null;
  const live = isLiveRunNode(runNode);
  const previews = visibleOutputs.flatMap((output) => {
    const outputIndex = runNode.output_assets.indexOf(output);
    const preview = markLive(
      previewablePipelineOutput(
        output,
        outputIndex,
        projectId,
        runNode.run_id,
        runNode.node_key,
      ),
      live,
    );
    return preview ? [preview] : [];
  });
  return (
    <div className="mb-2 rounded border border-border bg-muted/20 px-2 py-2">
      <div className="text-caption font-semibold text-muted-foreground">
        {i18nT("Outputs")}
      </div>
      <div className="mt-1.5">
        {previews.length > 0 ? (
          <PipelineOutputPreviewList
            outputs={previews}
            compact
            onOpenPreview={(index) => {
              const preview = previews[index];
              if (preview) onOpenPreview(preview);
            }}
          />
        ) : (
          <div className="space-y-1.5">
            {visibleOutputs.map((output, index) => (
              <div
                key={`${String(output.asset_kind)}-${String(output.asset_id)}-${index}`}
                className="truncate text-caption font-medium text-foreground"
              >
                {outputAssetLabel(output)}
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
