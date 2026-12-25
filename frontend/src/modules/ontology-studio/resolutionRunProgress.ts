import { formatNumber, getActiveLocale } from "@/lib/i18n";
import type { EntityResolutionRun } from "@/modules/admin/entityResolutionTypes";

export const RESOLUTION_STEPS = [
  { key: "preflight", label: "Prepare", title: "Preparing project data" },
  { key: "embedding", label: "Embed", title: "Embedding entities" },
  { key: "blocking", label: "Find pairs", title: "Finding candidate pairs" },
  { key: "scoring", label: "Score", title: "Scoring candidates" },
  { key: "decisions", label: "Decide", title: "Writing decisions" },
  { key: "apply", label: "Merge", title: "Applying merges" },
  { key: "finalize", label: "Finish", title: "Finalizing" },
] as const;

const OPERATION_LABELS: Record<string, string> = {
  identifier_claim_backfill: "Rebuilding identifier claims",
  embedding_backfill: "Checking entity embeddings",
  identity_statistics: "Calculating identity statistics",
  active_entity_count: "Counting active entities",
  activation_candidates: "Finding entities ready for activation",
};

export interface ResolutionProgressView {
  title: string;
  detail: string;
  stepLabel: string;
  updatedLabel: string | null;
}

function positiveNumber(value: unknown): number | null {
  if (value === null || value === undefined || value === "") return null;
  const parsed = Number(value);
  return Number.isFinite(parsed) && parsed >= 0 ? parsed : null;
}

function compactDuration(milliseconds: number): string {
  const seconds = Math.max(0, Math.floor(milliseconds / 1_000));
  if (seconds < 60) return `${seconds}s`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes}m ${seconds % 60}s`;
  const hours = Math.floor(minutes / 60);
  return `${hours}h ${minutes % 60}m`;
}

function ageLabel(
  value: string | null | undefined,
  now: number,
): string | null {
  if (!value) return null;
  const timestamp = new Date(value).getTime();
  if (!Number.isFinite(timestamp)) return null;
  return compactDuration(now - timestamp);
}

function countLabel(
  completed: number,
  total: number,
  unit: string | undefined,
  locale: string,
): string {
  const noun = unit?.trim() || "items";
  return `${formatNumber(completed, locale)} of ${formatNumber(total, locale)} ${noun}`;
}

const WORKING_STATUSES = new Set(["queued", "running", "cancelling"]);

/**
 * The run the monitor follows: the one doing work, else a follow-up that a
 * source refresh requested and that waits for its turn.
 */
export function activeResolutionRun(
  runs: EntityResolutionRun[],
): EntityResolutionRun | null {
  return (
    runs.find((run) => WORKING_STATUSES.has(run.status)) ??
    runs.find((run) => run.status === "pending") ??
    null
  );
}

export function resolutionProgressView(
  run: EntityResolutionRun,
  now = Date.now(),
  locale = getActiveLocale(),
): ResolutionProgressView {
  if (run.status === "queued") {
    const queuedFor = ageLabel(run.created_at, now);
    return {
      title: "Waiting for a worker",
      detail: queuedFor
        ? `Queued for ${queuedFor}. Starts when a resolution worker is available.`
        : "Starts when a resolution worker is available.",
      stepLabel: "Queued",
      updatedLabel: null,
    };
  }

  if (run.status === "pending") {
    return {
      title: "Waiting for the current run",
      detail:
        "A source refresh added or changed entities. Starts when the current run for this type finishes.",
      stepLabel: "Pending",
      updatedLabel: null,
    };
  }

  if (run.status === "cancelling") {
    return {
      title: "Stopping safely",
      detail:
        "Waiting for the current operation to reach a durable checkpoint.",
      stepLabel: "Cancelling",
      updatedLabel: ageLabel(run.progress?.updated_at, now),
    };
  }

  const progress = run.progress ?? {};
  const detail = progress.detail ?? {};
  const stage = progress.stage ?? "";
  const stageIndex = positiveNumber(progress.stage_index) ?? 0;
  const stageTotal = positiveNumber(progress.stage_total) ?? 0;
  const operation = detail.operation ?? "";
  const operationLabel =
    detail.operation_label ?? OPERATION_LABELS[operation] ?? null;

  const completed =
    positiveNumber(detail.operation_completed) ??
    (stage === "embedding" ? positiveNumber(detail.entities_embedded) : null) ??
    (stage === "scoring" ? positiveNumber(detail.pairs_scored) : null);
  const total =
    positiveNumber(detail.operation_total) ??
    (stage === "embedding" ? positiveNumber(detail.entities_total) : null) ??
    (stage === "scoring" ? positiveNumber(detail.pairs_total) : null);
  const operationStartedAt = detail.operation_started_at ?? run.started_at;
  const elapsed = ageLabel(operationStartedAt, now);
  const stageDefinition = RESOLUTION_STEPS.find((step) => step.key === stage);

  const detailParts: string[] = [];
  if (operationLabel) detailParts.push(operationLabel);
  if (completed !== null && total !== null && total > 0) {
    detailParts.push(
      stage === "scoring" && detail.pass_number
        ? `${formatNumber(completed, locale)} scored · ${formatNumber(total, locale)} candidates found so far`
        : countLabel(completed, total, detail.operation_unit, locale),
    );
  }
  if (
    stage === "scoring" &&
    run.engine === "learned_cross_encoder" &&
    !completed
  ) {
    detailParts.push(
      "Waiting for model scores. First use or use after idle may take around 10 minutes to prepare M3.",
    );
  }
  if (elapsed) detailParts.push(`${elapsed} elapsed`);
  if (detailParts.length === 0) {
    detailParts.push(
      stage === "preflight"
        ? "Checking identifiers, embeddings, and project statistics."
        : "The worker is processing this stage.",
    );
  }

  return {
    title: `${detail.pass_number ? `Pass ${detail.pass_number} · ` : ""}${stageDefinition?.title ?? run.status}`,
    detail: detailParts.join(" · "),
    stepLabel:
      stageTotal > 0 && stageIndex > 0
        ? `Step ${stageIndex} of ${stageTotal}`
        : run.status,
    updatedLabel: ageLabel(progress.updated_at, now),
  };
}
