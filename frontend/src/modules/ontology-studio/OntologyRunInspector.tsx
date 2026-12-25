import { useState } from "react";
import {
  IconPlayerPause,
  IconPlayerPlay,
  IconPlayerStop,
} from "@tabler/icons-react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { formatDateTime, formatNumber } from "@/lib/format";
import { defineSourceText, useI18n } from "@/lib/i18n";
import {
  cancelExtractionBatch,
  pauseExtractionBatch,
  resumeExtractionBatch,
  type ExtractionBatchRead,
} from "@/modules/admin/ontologyCompleteness/extractionBatchApi";
import type { ProjectionRunDetailItem } from "@/modules/admin/ontologyProjectionRuns/types";
import { statusLabel } from "@/modules/admin/ontologyCompleteness/helpers";
import {
  cancelTabularMaterializationRun,
  isTabularRunActive,
  type ProjectTabularOntologyRun,
} from "@/modules/tabular-ontology/api";
import { MappingPurgeLoader } from "@/modules/tabular-ontology/MappingPurgeControl";

import {
  FieldRow,
  Inspector,
  InspectorSection,
  StatusChip,
  type StatusTone,
} from "./ui";
import {
  isOntologyRunActive,
  ontologyRunKindLabel,
  type OntologyRunItem,
} from "./ontologyRunModel";
import { MaterializationTelemetry } from "./MaterializationTelemetry";
import { ProjectionRunInspector } from "./ProjectionRunInspector";

function statusTone(status: string): StatusTone {
  if (status === "completed") return "success";
  if (status === "running") return "active";
  if (status === "queued") return "info";
  if (status === "failed" || status === "blocked") return "danger";
  if (status === "stalled" || status === "completed_with_errors")
    return "warning";
  return "neutral";
}

export function OntologyRunInspector({
  item,
  reloadNonce,
  onProjectionDetail,
  onChanged,
  onClose,
}: {
  item: OntologyRunItem;
  reloadNonce: number;
  onProjectionDetail?: (item: ProjectionRunDetailItem) => void;
  onChanged: () => void;
  onClose: () => void;
}) {
  if (item.kind === "projection") {
    return (
      <ProjectionRunInspector
        key={item.id}
        runId={item.id}
        onDetail={onProjectionDetail}
        reloadNonce={reloadNonce}
        onChanged={onChanged}
        onClose={onClose}
      />
    );
  }
  return (
    <PrimaryRunInspector item={item} onChanged={onChanged} onClose={onClose} />
  );
}

function PrimaryRunInspector({
  item,
  onChanged,
  onClose,
}: {
  item: OntologyRunItem;
  onChanged: () => void;
  onClose: () => void;
}) {
  const { t: i18nT } = useI18n();
  const [action, setAction] = useState<string | null>(null);

  async function runAction(name: string, operation: () => Promise<unknown>) {
    setAction(name);
    try {
      await operation();
      toast.success(
        i18nT(name === "cancel" ? "Cancellation requested" : "Run updated"),
      );
      onChanged();
    } catch (cause) {
      toast.error(
        cause instanceof Error ? cause.message : i18nT("Run action failed"),
      );
    } finally {
      setAction(null);
    }
  }

  return (
    <Inspector
      title={item.title}
      subtitle={ontologyRunKindLabel(item.kind)}
      onClose={onClose}
      actions={
        <StatusChip tone={statusTone(item.status)}>
          {statusLabel(item.status)}
        </StatusChip>
      }
    >
      <InspectorSection label={defineSourceText("Now")}>
        <p className="text-sm font-medium">{item.progress.label}</p>
        {item.progress.detail ? (
          <p className="mt-0.5 text-xs tabular-nums text-muted-foreground">
            {item.progress.detail}
          </p>
        ) : null}
        <ProgressBar item={item} />
        <RunActions item={item} action={action} runAction={runAction} />
      </InspectorSection>

      {item.kind === "extraction" ? (
        <ExtractionDetails run={item.raw as ExtractionBatchRead} />
      ) : null}
      {item.kind === "materialization" ? (
        <MaterializationDetails
          run={item.raw as ProjectTabularOntologyRun}
          onChanged={onChanged}
        />
      ) : null}

      {item.error ? (
        <InspectorSection label={defineSourceText("Problem")}>
          <p className="whitespace-pre-wrap text-xs text-destructive">
            {item.error}
          </p>
        </InspectorSection>
      ) : null}

      <InspectorSection label={defineSourceText("Timing")}>
        <FieldRow label={item.kind === "materialization"
          ? defineSourceText("Submitted")
          : defineSourceText("Started")}>
          {formatDateTime(item.startedAt)}
        </FieldRow>
        {item.kind === "materialization" && (
          <FieldRow label={defineSourceText("Processing started")}>
            {formatDateTime((item.raw as ProjectTabularOntologyRun).first_claimed_at)}
          </FieldRow>
        )}
        <FieldRow label={defineSourceText("Completed")}>
          {formatDateTime(item.completedAt)}
        </FieldRow>
        <FieldRow label={defineSourceText("Run ID")}>
          <span className="break-all font-mono text-[11px]">{item.id}</span>
        </FieldRow>
      </InspectorSection>
    </Inspector>
  );
}

function ProgressBar({ item }: { item: OntologyRunItem }) {
  if (item.progress.fraction === null) return null;
  const percent = Math.round(item.progress.fraction * 100);
  return (
    <div
      className="mt-2 h-1.5 overflow-hidden rounded-full bg-muted"
      role="progressbar"
      aria-label={`${item.title}: ${item.progress.label}`}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={percent}
    >
      <div
        className="h-full rounded-full bg-primary transition-[width] duration-500"
        style={{ width: `${percent}%` }}
      />
    </div>
  );
}

function RunActions({
  item,
  action,
  runAction,
}: {
  item: OntologyRunItem;
  action: string | null;
  runAction: (name: string, operation: () => Promise<unknown>) => Promise<void>;
}) {
  const { t: i18nT } = useI18n();
  if (!isOntologyRunActive(item.status)) return null;
  if (item.kind === "extraction") {
    const run = item.raw as ExtractionBatchRead;
    return (
      <div className="mt-3 flex gap-1.5">
        {run.status === "paused" ? (
          <Button
            size="sm"
            variant="outline"
            disabled={action !== null}
            onClick={() =>
              void runAction("resume", () => resumeExtractionBatch(run.id))
            }
          >
            <IconPlayerPlay className="h-3.5 w-3.5" /> {i18nT("Resume")}
          </Button>
        ) : (
          <Button
            size="sm"
            variant="outline"
            disabled={action !== null}
            onClick={() =>
              void runAction("pause", () => pauseExtractionBatch(run.id))
            }
          >
            <IconPlayerPause className="h-3.5 w-3.5" /> {i18nT("Pause")}
          </Button>
        )}
        <CancelButton
          disabled={action !== null}
          onClick={() =>
            void runAction("cancel", () => cancelExtractionBatch(run.id))
          }
        />
      </div>
    );
  }
  if (item.kind === "materialization") {
    const run = item.raw as ProjectTabularOntologyRun;
    if (!isTabularRunActive(run.status)) return null;
    return (
      <div className="mt-3">
        <CancelButton
          disabled={action !== null || Boolean(run.cancel_requested_at)}
          onClick={() =>
            void runAction("cancel", () =>
              cancelTabularMaterializationRun(run.id),
            )
          }
        />
      </div>
    );
  }
  return null;
}

function CancelButton({
  disabled,
  onClick,
}: {
  disabled: boolean;
  onClick: () => void;
}) {
  const { t: i18nT } = useI18n();
  return (
    <Button size="sm" variant="outline" disabled={disabled} onClick={onClick}>
      <IconPlayerStop className="h-3.5 w-3.5" /> {i18nT("Cancel")}
    </Button>
  );
}

function ExtractionDetails({ run }: { run: ExtractionBatchRead }) {
  return (
    <InspectorSection label={defineSourceText("Documents")}>
      <FieldRow label={defineSourceText("Succeeded")}>
        {formatNumber(run.succeeded)}
      </FieldRow>
      <FieldRow label={defineSourceText("Failed")}>
        {formatNumber(run.failed)}
      </FieldRow>
      <FieldRow label={defineSourceText("Skipped")}>
        {formatNumber(run.skipped)}
      </FieldRow>
      <FieldRow label={defineSourceText("Rate")}>
        {run.throughput_per_min.toFixed(1)}/min
      </FieldRow>
      <FieldRow label={defineSourceText("Rate-limit stops")}>
        {formatNumber(run.rate_limit_hits)}
      </FieldRow>
    </InspectorSection>
  );
}

export function MaterializationDetails({
  run,
  onChanged,
}: {
  run: ProjectTabularOntologyRun;
  onChanged: () => void;
}) {
  // A failed run reports what it committed before it failed, but only when
  // its ledger certified the counts. Without the marker (a run recorded before
  // counts were tracked) the stored 0 is a column default, not a fact.
  const countsMarker = run.execution_options?.committed_counts as
    | { status?: string; reason?: string }
    | undefined;
  const failedCountsCertified =
    run.status === "failed" && countsMarker?.status === "ledger";
  const completed =
    ["completed", "completed_with_errors"].includes(run.status) ||
    failedCountsCertified;
  const countsUnavailableReason =
    run.status === "failed" && countsMarker?.status === "unavailable"
      ? (run.counts_unavailable_reason ?? countsMarker.reason ?? null)
      : null;
  return (
    <>
      <MaterializationTelemetry run={run} />
      <InspectorSection label={defineSourceText("Outputs")}>
        <FieldRow label={defineSourceText("Rows processed")}>
          {formatNumber(run.rows_processed)}
        </FieldRow>
        {completed ? (
          <>
            <FieldRow label={defineSourceText("Rows committed")}>
              {formatNumber(run.row_count)}
            </FieldRow>
            <FieldRow label={defineSourceText("Entities")}>
              {formatNumber(run.entity_count)}
            </FieldRow>
            <FieldRow label={defineSourceText("Relationships")}>
              {formatNumber(run.relationship_count)}
            </FieldRow>
            <FieldRow label={defineSourceText("Failed rows")}>
              {formatNumber(run.failed_row_count)}
            </FieldRow>
          </>
        ) : countsUnavailableReason ? (
          <FieldRow label={defineSourceText("Counts unavailable")}>
            {countsUnavailableReason}
          </FieldRow>
        ) : (
          <FieldRow label={defineSourceText("Persisted outputs")}>
            <span className="text-muted-foreground">
              {isTabularRunActive(run.status)
                ? defineSourceText("Run in progress; final counts pending")
                : defineSourceText(
                    "Run did not finish; preview cleanup for exact counts",
                  )}
            </span>
          </FieldRow>
        )}
        <FieldRow label={defineSourceText("Attempt")}>
          {defineSourceText("{value0} of {value1}", {
            value0: run.health.attempt_count,
            value1: run.health.max_attempts,
          })}
        </FieldRow>
      </InspectorSection>
      <InspectorSection label={defineSourceText("Mapping cleanup")}>
        <MappingPurgeLoader mappingId={run.mapping_id} onChanged={onChanged} />
      </InspectorSection>
    </>
  );
}
