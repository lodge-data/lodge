import { Button } from "@/components/ui/button";
import { useI18n } from "@/lib/i18n";

import { formatEventMessage, formatTime } from "./pipelineRunEventText";
import type { RunEventsState } from "./useRunEvents";

/** Reads the page of events before the first one shown, when there is one. */
export function LoadEarlierRunEvents({ runEvents }: { runEvents: RunEventsState }) {
  const { t: i18nT } = useI18n();
  if (runEvents.error || !runEvents.hasEarlier) return null;
  return (
    <div className="px-1 pb-1.5">
      <Button
        type="button"
        variant="outline"
        size="sm"
        disabled={runEvents.loadingEarlier}
        onClick={runEvents.loadEarlier}
      >
        {runEvents.loadingEarlier
          ? i18nT("Loading earlier events...")
          : i18nT("Load earlier events")}
      </Button>
    </div>
  );
}


/** Everything the run recorded, across all steps. */
export function PipelineRunEventLog({
  runEvents,
  stepName,
}: {
  runEvents: RunEventsState;
  stepName: (nodeKey: string) => string;
}) {
  const { t: i18nT } = useI18n();
  const { events, error } = runEvents;

  return (
    <details className="rounded border">
      <summary className="cursor-pointer px-3 py-2 text-xs font-medium text-muted-foreground underline-offset-2 hover:underline">
        {i18nT("Run log")}
      </summary>
      <div className="max-h-80 overflow-y-auto border-t p-2 text-xs">
        {error && (
          <div className="rounded border border-destructive/40 bg-destructive/5 px-3 py-2 text-destructive">
            {error}
          </div>
        )}
        {!error && events === null && (
          <div className="px-1 py-1 text-muted-foreground">
            {i18nT("Loading run log...")}
          </div>
        )}
        {!error && events !== null && events.length === 0 && (
          <div className="px-1 py-1 text-muted-foreground">
            {i18nT("No events were recorded for this run.")}
          </div>
        )}
        <LoadEarlierRunEvents runEvents={runEvents} />
        {!error &&
          events?.map((event) => (
            <div
              key={event.id}
              className="grid grid-cols-[5.25rem_minmax(0,1fr)] gap-x-3 border-b border-border/60 px-1 py-1.5 last:border-b-0"
            >
              <span className="font-mono text-caption text-muted-foreground">
                {formatTime(event.emitted_at)}
              </span>
              <span
                className={
                  event.kind.endsWith(".failed")
                    ? "break-words text-destructive"
                    : "break-words"
                }
              >
                <span className="font-medium">
                  {event.node_key
                    ? stepName(event.node_key)
                    : i18nT("Pipeline")}
                </span>{" "}
                {formatEventMessage(event)}
              </span>
            </div>
          ))}
      </div>
    </details>
  );
}
