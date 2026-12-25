import type { ExtractionBatchRead } from "@/modules/admin/ontologyCompleteness/extractionBatchApi";
import type { ProjectionRunListItem } from "@/modules/admin/ontologyProjectionRuns/types";
import type { ProjectTabularOntologyRun } from "@/modules/tabular-ontology/api";
import {
  phaseProgress,
  phaseProgressDetail,
  progressFraction,
  stageLabel,
} from "@/modules/tabular-ontology/materializationProgress";
import { formatNumber } from "@/lib/format";
import { defineSourceText } from "@/lib/i18n";

export type OntologyRunKind = "extraction" | "materialization" | "projection";

export type OntologyRunRaw =
  | ExtractionBatchRead
  | ProjectTabularOntologyRun
  | ProjectionRunListItem;

export interface OntologyRunProgress {
  label: string;
  detail: string | null;
  fraction: number | null;
  completed: number | null;
  total: number | null;
}

export interface OntologyRunItem {
  key: string;
  id: string;
  kind: OntologyRunKind;
  title: string;
  subtitle: string | null;
  status: string;
  startedAt: string;
  completedAt: string | null;
  progress: OntologyRunProgress;
  error: string | null;
  sourceAssetId: string | null;
  raw: OntologyRunRaw;
}

export interface OntologyRunSources {
  extractions: ExtractionBatchRead[];
  materializations: ProjectTabularOntologyRun[];
  projections: ProjectionRunListItem[];
}

const ACTIVE_STATUSES = new Set([
  "queued",
  "running",
  "paused",
  "stalled",
  "cancelling",
]);

const ATTENTION_STATUSES = new Set([
  "blocked",
  "completed_with_errors",
  "failed",
  "stalled",
]);

export function isOntologyRunActive(status: string): boolean {
  return ACTIVE_STATUSES.has(status);
}

export function ontologyRunNeedsAttention(status: string): boolean {
  return ATTENTION_STATUSES.has(status);
}

export function ontologyRunKindLabel(kind: OntologyRunKind): string {
  return {
    extraction: "Documents",
    materialization: "DataTables",
    projection: "Projection detail",
  }[kind];
}

export function buildOntologyRuns(
  sources: OntologyRunSources,
): OntologyRunItem[] {
  const items = [
    ...sources.extractions.map(extractionRun),
    ...sources.materializations.map(materializationRun),
    // A tabular materialization's projection is an implementation phase of
    // that same user operation. Listing both is what made failed games look
    // live and players appear several times. Other projections remain visible.
    ...sources.projections
      .filter(
        (run) =>
          run.source.source_materialization_id === null ||
          run.projector.projector_key !== "tabular_entity_projector",
      )
      .map(projectionRun),
  ];
  return items.sort((left, right) => {
    const activeOrder =
      Number(isOntologyRunActive(right.status)) -
      Number(isOntologyRunActive(left.status));
    if (activeOrder !== 0) return activeOrder;
    return Date.parse(right.startedAt) - Date.parse(left.startedAt);
  });
}

function extractionRun(run: ExtractionBatchRead): OntologyRunItem {
  return {
    key: `extraction:${run.id}`,
    id: run.id,
    kind: "extraction",
    title: defineSourceText("Document extraction"),
    subtitle: extractionScopeLabel(run.scope_kind),
    status: run.status,
    startedAt: run.started_at ?? run.created_at,
    completedAt: run.completed_at,
    progress: {
      label: extractionProgressLabel(run),
      detail: defineSourceText("{value0} / {value1} documents", {
        value0: formatNumber(run.processed),
        value1: formatNumber(run.total_documents),
      }),
      fraction: clampFraction(run.progress),
      completed: run.processed,
      total: run.total_documents,
    },
    error: run.last_error,
    sourceAssetId: null,
    raw: run,
  };
}

function materializationRun(run: ProjectTabularOntologyRun): OntologyRunItem {
  const retry = (run.execution_options.lock_contention_retry ??
    run.execution_options.statement_timeout_retry) as
    | { reason?: string; error?: string }
    | undefined;
  const previousAttemptError =
    ["queued", "running", "stalled"].includes(run.status) &&
    retry?.reason &&
    retry?.error &&
    run.error === `${retry.reason}\n${retry.error}`;

  return {
    key: `materialization:${run.id}`,
    id: run.id,
    kind: "materialization",
    title: run.datatable_name,
    subtitle: run.mapping_name,
    status: run.status,
    startedAt: run.started_at,
    completedAt: run.completed_at,
    progress: {
      label: stageLabel(run),
      detail: phaseProgressDetail(run),
      fraction: progressFraction(run),
      completed: phaseProgress(run).completed ?? 0,
      total: phaseProgress(run).total,
    },
    error:
      (previousAttemptError ? null : run.error) ||
      (run.status === "queued" ? null : run.health.blocked_reason),
    sourceAssetId: run.datatable_id,
    raw: run,
  };
}

function projectionRun(run: ProjectionRunListItem): OntologyRunItem {
  const currentStage = Object.entries(run.stages_compact).find(([, status]) =>
    ACTIVE_STATUSES.has(status),
  );
  return {
    key: `projection:${run.id}`,
    id: run.id,
    kind: "projection",
    title: run.source.label,
    subtitle: run.projector.label,
    status: run.status,
    startedAt: run.started_at,
    completedAt: run.completed_at,
    progress: {
      label: currentStage ? humanize(currentStage[0]) : humanize(run.status),
      detail:
        !isOntologyRunActive(run.status) && !run.counts_stamped
          ? defineSourceText("Output counts not finalized")
          : null,
      fraction: run.status === "completed" ? 1 : null,
      completed: null,
      total: null,
    },
    error: run.failure_summary,
    sourceAssetId: run.source.asset_id,
    raw: run,
  };
}

function extractionProgressLabel(run: ExtractionBatchRead): string {
  if (run.status === "queued") return defineSourceText("Waiting for a worker");
  if (run.status === "paused") return defineSourceText("Paused");
  if (run.status === "running") return defineSourceText("Extracting documents");
  return humanize(run.status);
}

function extractionScopeLabel(scope: string): string {
  return (
    {
      all: defineSourceText("All documents"),
      stale: defineSourceText("Changed documents"),
      never_run: defineSourceText("New documents"),
      selected: defineSourceText("Selected documents"),
    }[scope] ?? humanize(scope)
  );
}

function clampFraction(value: number): number {
  if (!Number.isFinite(value)) return 0;
  return Math.max(0, Math.min(1, value));
}

export function humanize(value: string): string {
  const normalized = value.replace(/[_-]+/g, " ").trim();
  if (!normalized) return defineSourceText("Unknown");
  return normalized.charAt(0).toUpperCase() + normalized.slice(1);
}
