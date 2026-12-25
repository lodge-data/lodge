import { Pill } from "@/components/ui/pill";
import { defineSourceText } from "@/lib/i18n";
import { RunTime } from "@/modules/library/RunHealthRow";
import type { ConnectionSyncSchedule } from "../useSyncSchedules";
import { scheduleLines, type NextSync } from "./syncInventory";

/** A value the viewer may not see because pipelines are hidden from them. */
export function Hidden() {
  return <span className="text-muted-foreground">{defineSourceText("Hidden")}</span>;
}

/** The "When it syncs" cell: each pipeline that syncs the connection and what starts it. */
export function ScheduleCell({
  pipelines,
  canSeePipelines,
  connectorsById,
}: {
  pipelines: ConnectionSyncSchedule["pipelines"];
  canSeePipelines: boolean;
  connectorsById: ReadonlyMap<string, { display_name: string }>;
}) {
  if (!canSeePipelines) return <Hidden />;
  return (
    <ul className="max-h-28 space-y-1 overflow-y-auto">
      {scheduleLines(pipelines, connectorsById).map((line) => (
        <li key={line.pipelineId} className="min-w-0">
          <span className="block break-words">
            {line.starts.length > 0
              ? line.starts.join(defineSourceText(", or "))
              : defineSourceText("No start turned on")}
            {line.paused && (
              <span className="ml-1.5 inline-block">
                <Pill tone="warn">{defineSourceText("Paused")}</Pill>
              </span>
            )}
          </span>
          <span className="block break-words text-xs text-muted-foreground">
            {defineSourceText("Pipeline: {value0}", { value0: line.pipelineName })}
          </span>
        </li>
      ))}
    </ul>
  );
}

export function NextSyncLabel({ next }: { next: NextSync }) {
  switch (next.kind) {
    case "at":
      return <RunTime value={next.at} className="text-sm text-foreground" />;
    case "on_new_data":
      return <span>{defineSourceText("When new data arrives")}</span>;
    case "scheduled":
      return <span>{defineSourceText("On its schedule")}</span>;
    case "paused":
      return <span className="text-amber-700 dark:text-amber-300">{defineSourceText("Paused")}</span>;
    case "manual":
      return (
        <span className="text-muted-foreground">{defineSourceText("Only when run by hand")}</span>
      );
    case "never":
      return <span className="text-muted-foreground">{defineSourceText("Never")}</span>;
  }
}
