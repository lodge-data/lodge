import type { AdminConnector } from "@/api/types";
import type { ManagedPipelineRunNodeRead } from "../api";
import { InspectorSection, InspectorStatusPill } from "./Inspector";
import { inspectorNumberOrNull } from "./inspectorUtils";
import { RunNodeActivityDetails } from "./RunNodeActivityDetails";
import { PurgeNodeOutputsButton } from "./PurgeNodeOutputsButton";
import { RunNodeFailureDetails } from "./RunNodeFailureDetails";
import { defineSourceText, useI18n, getActiveLocale } from "@/lib/i18n";

export function PipelineRunSection({
  projectId,
  runNode,
}: {
  projectId: string;
  runNode: ManagedPipelineRunNodeRead;
}) {
  const { rich: i18nRich } = useI18n();
  const counts = runNode.counts ?? {};
  const total = inspectorNumberOrNull(counts.total_files);
  const processed = inspectorNumberOrNull(counts.processed_files);
  const skipped = inspectorNumberOrNull(counts.skipped_files);
  const failed = inspectorNumberOrNull(counts.failed_files);
  // A source that reads as it goes reports the count found so far as its
  // total until the run ends; showing "N of N" then reads as finished.
  const totalKnown = counts.total_known !== false;
  const phase = typeof counts.phase === "string" ? counts.phase : null;
  const statusMessage =
    typeof counts.status_message === "string" ? counts.status_message : null;
  return (
    <InspectorSection label={defineSourceText("Last run on this pipeline")}>
      <div className="rounded border border-border bg-muted/20 px-3 py-2 text-meta">
        <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
          <InspectorStatusPill status={runNode.status} />
          {processed !== null && total !== null && totalKnown && (
            <span>
              {i18nRich("<tag0>{value0}</tag0> of {value1} files", {
                value0: processed.toLocaleString(getActiveLocale()),
                tag0: (chunks) => <strong>{chunks}</strong>,
                value1: total.toLocaleString(getActiveLocale()),
              })}
            </span>
          )}
          {processed !== null && !totalKnown && (
            <span>
              {i18nRich("<tag0>{value0}</tag0> files so far", {
                value0: processed.toLocaleString(getActiveLocale()),
                tag0: (chunks) => <strong>{chunks}</strong>,
              })}
            </span>
          )}
          {skipped !== null && skipped > 0 && (
            <span className="text-muted-foreground">
              {i18nRich("· {value0} skipped", {
                value0: skipped.toLocaleString(getActiveLocale()),
              })}
            </span>
          )}
          {failed !== null && failed > 0 && (
            <span className="text-red-700 dark:text-red-300">
              {i18nRich("· {value0} failed", {
                value0: failed.toLocaleString(getActiveLocale()),
              })}
            </span>
          )}
          {phase && (
            <span className="text-muted-foreground">
              {i18nRich("· phase {value0}", { value0: phase })}
            </span>
          )}
        </div>
        {statusMessage && (
          <div
            className="mt-2 border-l-2 border-amber-500/50 pl-2 text-label text-muted-foreground"
            role="status"
            aria-live="polite"
          >
            {statusMessage}
          </div>
        )}
        <RunNodeFailureDetails runNode={runNode} />
        <RunNodeActivityDetails runNode={runNode} projectId={projectId} />
        {runNode.output_assets.length > 0 && (
          <PurgeNodeOutputsButton
            definitionId={runNode.definition_id}
            nodeKey={runNode.node_key}
            className="mt-2 border-t border-border pt-2"
          />
        )}
      </div>
    </InspectorSection>
  );
}

export function StatusBadge({ status }: { status: AdminConnector["status"] }) {
  const palette: Record<AdminConnector["status"], string> = {
    active: "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300",
    error: "bg-red-500/15 text-red-700 dark:text-red-300",
    disconnected: "bg-muted text-muted-foreground",
  };
  return (
    <span
      className={`rounded-full px-2 py-0.5 text-caption font-medium uppercase tracking-wide ${palette[status]}`}
    >
      {status}
    </span>
  );
}
