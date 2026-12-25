import type { LocalizedText } from "@/lib/i18n";

import {
  defineText,
  defineSourceText,
  getActiveLocale,
  localizeText,
} from "@/lib/i18n";
import {
  getTabularMaterializationRun,
  TABULAR_RUN_TERMINAL,
  type TabularOntologyRun,
} from "./api";

/** Human labels for the worker's stage values. */
const STAGE_LABELS: Record<string, LocalizedText> = {
  queued: defineText("Queued"),
  checking_prepared_rows: defineSourceText("Checking saved input records"),
  reusing_prepared_rows: defineSourceText("Reusing saved input records"),
  discarding_incomplete_preparation: defineSourceText(
    "Retiring incomplete saved inputs",
  ),
  checking_relationship_evidence: defineSourceText(
    "Checking existing relationship sources",
  ),
  loading_relationship_targets: defineSourceText("Loading related records"),
  completion: defineSourceText("Finishing run"),
  stale_cleanup: defineSourceText("Removing outdated outputs"),
  entity_profiles: defineSourceText("Refreshing record profiles"),
  verifying_resume: defineSourceText("Checking saved progress"),
  semantic_fact_lift: defineSourceText("Updating derived facts"),
  clear_resume_cursor: defineSourceText("Clearing saved progress"),
  inferred_relationships: defineSourceText("Updating inferred relationships"),
  "pre_core.context_setup": defineSourceText("Preparing run"),
  schedule_property_index: defineSourceText("Scheduling search updates"),
  archiving_stale_entities: defineSourceText("Archiving outdated records"),
  identifier_claim_cleanup: defineSourceText("Removing outdated identifiers"),
  loading_existing_outputs: defineSourceText("Loading existing records"),
  entity_projection_columns: defineSourceText("Preparing record fields"),
  "phase_commit.primary_graph": defineSourceText(
    "Saving record and relationship changes",
  ),
  property_provenance_cleanup: defineSourceText(
    "Removing outdated property sources",
  ),
  archiving_stale_entity_types: defineSourceText(
    "Archiving outdated record types",
  ),
  persisting_identifier_claims: defineSourceText("Recording identifiers"),
  relationship_bundle_finalize: defineSourceText(
    "Finishing relationship sources",
  ),
  "pre_core.compile_ontology_contract": defineSourceText(
    "Checking mapping rules",
  ),
  "pre_core.resolve_projection_policy": defineSourceText(
    "Checking mapping policy",
  ),
  cleaning_stale_relationship_outputs: defineSourceText(
    "Removing outdated relationships",
  ),
  relationship_read_model_maintenance: defineSourceText(
    "Updating relationship views",
  ),
  "time_series_source_refs.deferred_until_completion": defineSourceText(
    "Scheduling time-series links",
  ),
  "completion.record_outputs": defineSourceText("Recording run outputs"),
  "completion.flush_projection": defineSourceText("Saving run audit"),
  "completion.flush_output_link": defineSourceText("Saving output links"),
  "completion.mark_projection_stages": defineSourceText("Finalizing run audit"),
  "completion.source_resolution_contract": defineSourceText(
    "Checking record matching rules",
  ),

  reading_rows: defineText("Reading rows"),
  preparing_rows: defineText("Preparing rows"),
  preparing_time_series_values: defineText("Preparing time-series values"),
  ordering_time_series_timestamps: defineText("Ordering observation times"),
  reducing_time_series_properties: defineText(
    "Summarizing time-series properties",
  ),
  linking_time_series_values: defineText("Matching summaries to records"),
  finalizing_time_series_values: defineText("Saving time-series summaries"),
  // Row-scan phases: a re-materialization re-reads every source row and
  // upserts by identity, so existing entities are updated in place, not
  // recreated. The labels must not read as bulk entity creation.
  projecting_entities: defineText("Matching rows to entities"),
  persisting_entities: defineText("Writing entity updates"),
  persisting_relationships: defineSourceText("Writing relationship updates"),
  persisting_relationship_evidence: defineSourceText(
    "Recording relationship sources",
  ),
  persisting_entity_contributions: defineSourceText("Recording record sources"),
  stale_entity_key_candidates: defineSourceText("Checking previous records"),
  cleaning_relationship_evidence: defineSourceText(
    "Removing outdated relationship evidence",
  ),
  cleaning_record_sources: defineSourceText("Removing outdated record sources"),
  cleaning_stale_outputs: defineText("Cleaning up stale outputs"),
  purging_stale_properties: defineText("Purging stale properties"),
  writing_property_provenance: defineText("Recording property sources"),
  writing_time_series_refs: defineText("Linking time-series properties"),
  indexing_source_records: defineText("Indexing source records"),
  preparing_relationship_records: defineText(
    "Preparing records for relationships",
  ),
  matching_relationship_sources: defineText("Matching relationship sources"),
  checking_relationship_source_coverage: defineText(
    "Checking relationship sources",
  ),
  matching_relationship_targets: defineText("Matching related records"),
  linking_relationship_records: defineText("Building relationships"),
  checking_relationship_values: defineText("Checking relationship values"),
  consolidating_relationship_values: defineText(
    "Consolidating relationship values",
  ),
  saving_relationship_observations: defineText(
    "Saving relationship observations",
  ),
  projecting_relationships: defineText("Linking related records"),
  graph_ready_indexing_properties: defineText("Ready; indexing filters"),
  syncing_property_values: defineText("Ready; indexing filters"),
  materializing_profiles: defineText("Refreshing entity profiles"),
  initializing_object_states: defineText("Starting object lifecycles"),
  finalizing: defineText("Finalizing"),
  cancelled: defineText("Cancelled"),
};

export function stageLabel(run: TabularOntologyRun): string {
  if (TABULAR_RUN_TERMINAL.includes(run.status) && run.property_index) {
    if (run.property_index.status === "failed") {
      return defineSourceText("Property indexing failed");
    }
    if (run.property_index.status === "cancelled") {
      return defineSourceText("Property indexing cancelled");
    }
    if (!TABULAR_RUN_TERMINAL.includes(run.property_index.status)) {
      return defineSourceText("Indexing properties");
    }
  }
  if (run.status === "completed") return defineSourceText("Completed");
  if (run.status === "completed_with_errors")
    return defineSourceText("Completed with errors");
  if (run.status === "failed") return defineSourceText("Failed");
  if (run.status === "cancelled") return defineSourceText("Cancelled");
  if (run.status === "queued") return defineSourceText("Queued");
  const stage = run.stage
    ? localizeText(STAGE_LABELS[run.stage] ?? run.stage)
    : null;
  // A stalled run is still holding its worker, so it must not read as
  // "Working". Naming the stage it stopped in is the whole point: "Stalled at
  // Reading rows" is actionable, a spinner for eleven minutes is not.
  if (run.status === "stalled") {
    return stage
      ? defineSourceText("Stalled at {value0}", { value0: stage.toLowerCase() })
      : defineSourceText("Stalled");
  }
  if (stage && run.stage && STAGE_LABELS[run.stage]) return stage;
  if (run.stage) {
    const words = run.stage.replace(/[_.]+/g, " ");
    return words.charAt(0).toUpperCase() + words.slice(1);
  }
  return run.status === "running" ? defineSourceText("Working") : run.status;
}

const SOURCE_ROW_STAGES = new Set([
  "reading_rows",
  "preparing_rows",
  "projecting_entities",
  "persisting_entities",
]);

/** Counts describe the current operation, never an estimated whole-run percentage. */
export function phaseProgress(run: TabularOntologyRun) {
  if (
    TABULAR_RUN_TERMINAL.includes(run.status) &&
    run.property_index &&
    !isTerminal(run)
  ) {
    const child = run.property_index;
    return {
      completed:
        typeof child.rows_processed === "number" &&
        Number.isFinite(child.rows_processed)
          ? Math.max(0, child.rows_processed)
          : null,
      total:
        typeof child.rows_total === "number" &&
        Number.isFinite(child.rows_total)
          ? Math.max(0, child.rows_total)
          : null,
    };
  }
  if (TABULAR_RUN_TERMINAL.includes(run.status) || run.status === "queued") {
    return { completed: null, total: null };
  }
  const phase = run.phase_progress;
  if (
    phase &&
    (phase.stage === run.stage ||
      (phase.stage === "persisting_entity_values" &&
        run.stage === "persisting_entities"))
  ) {
    return {
      completed:
        typeof phase.completed === "number" && Number.isFinite(phase.completed)
          ? Math.max(0, phase.completed)
          : null,
      total:
        typeof phase.total === "number" && Number.isFinite(phase.total)
          ? Math.max(0, phase.total)
          : null,
    };
  }
  // Older workers already expose cleanup counters in their timing snapshot.
  if (run.stage === "cleaning_relationship_evidence") {
    const timings = run.execution_options.stage_timings as
      | {
          items?: Record<string, number>;
        }
      | undefined;
    return {
      completed:
        timings?.items?.[
          "stale_cleanup.delete_relationship_outputs.scan_page"
        ] ?? null,
      total: null,
    };
  }
  if (SOURCE_ROW_STAGES.has(run.stage ?? "")) {
    return {
      completed: run.rows_processed,
      total: run.rows_total > 0 ? run.rows_total : null,
    };
  }
  return { completed: null, total: null };
}

function queuedDetail(position: number | null | undefined): string {
  if (position == null) return defineSourceText("Waiting for a worker");
  if (position === 0) return defineSourceText("Next in line for a worker");
  if (position === 1)
    return defineSourceText("Waiting for a worker: 1 job ahead");
  return defineSourceText("Waiting for a worker: {value0} jobs ahead", {
    value0: position.toLocaleString(getActiveLocale()),
  });
}

/** "starts in about N minutes" for a queued run's estimate, or null. */
export function estimatedStart(
  seconds: number | null | undefined,
): string | null {
  if (seconds == null) return null;
  if (seconds < 60) return defineSourceText("starts in under a minute");
  const minutes = Math.round(seconds / 60);
  // Minutes up to an hour and a half, so the hour count is never "1 hours".
  if (minutes < 90) {
    return minutes === 1
      ? defineSourceText("starts in about 1 minute")
      : defineSourceText("starts in about {value0} minutes", {
          value0: minutes.toLocaleString(getActiveLocale()),
        });
  }
  const hours = Math.round(seconds / 360) / 10;
  return defineSourceText("starts in about {value0} hours", {
    value0: hours.toLocaleString(getActiveLocale()),
  });
}

export function phaseProgressDetail(run: TabularOntologyRun): string {
  if (
    TABULAR_RUN_TERMINAL.includes(run.status) &&
    run.property_index &&
    !isTerminal(run)
  ) {
    const { completed, total } = phaseProgress(run);
    if (completed === null || total === null)
      return defineSourceText("Waiting for phase progress");
    return defineSourceText("{value0} / {value1} indexed", {
      value0: completed.toLocaleString(getActiveLocale()),
      value1: total.toLocaleString(getActiveLocale()),
    });
  }
  if (run.status === "completed" && run.unchanged_input_of_run_id) {
    return defineSourceText(
      "No changes in its source rows: kept the last load's results",
    );
  }
  if (TABULAR_RUN_TERMINAL.includes(run.status)) {
    return defineSourceText("{value0} source rows processed", {
      value0: run.rows_processed.toLocaleString(getActiveLocale()),
    });
  }
  if (run.status === "queued") {
    const waiting =
      run.health.blocked_reason || queuedDetail(run.queue_position);
    const estimate = estimatedStart(run.estimated_wait_seconds);
    return estimate ? `${waiting} (${estimate})` : waiting;
  }
  const { completed, total } = phaseProgress(run);
  if (completed === null) return defineSourceText("Waiting for phase progress");
  const value0 = completed.toLocaleString(getActiveLocale());
  if (run.stage === "reducing_time_series_properties" && total !== null) {
    return defineSourceText("{value0} / {value1} properties summarized", {
      value0,
      value1: total.toLocaleString(getActiveLocale()),
    });
  }
  if (run.stage === "cleaning_relationship_evidence") {
    return defineSourceText("{value0} evidence records checked", { value0 });
  }
  if (total !== null && total > 0) {
    return defineSourceText("{value0} / {value1} in this step", {
      value0,
      value1: total.toLocaleString(getActiveLocale()),
    });
  }
  return defineSourceText("{value0} processed in this step", { value0 });
}

/** Fraction of this phase, or null when its total is unknown. */
export function progressFraction(run: TabularOntologyRun): number | null {
  const { completed, total } = phaseProgress(run);
  if (completed === null || total === null || total <= 0) return null;
  const fraction = completed / total;
  return Number.isFinite(fraction) ? Math.min(1, Math.max(0, fraction)) : null;
}

export function isTerminal(run: TabularOntologyRun): boolean {
  if (!TABULAR_RUN_TERMINAL.includes(run.status)) return false;
  const child = run.property_index;
  return !child || TABULAR_RUN_TERMINAL.includes(child.status);
}

/**
 * Poll a queued materialization until it reaches a terminal status.
 *
 * A large table runs for minutes, so the caller cannot simply await the
 * POST: it returns as soon as the run is QUEUED. Each poll is pushed to
 * `onUpdate` so the panel can render live stage and row progress.
 *
 * A transient poll failure does not abort the run -- the work continues in
 * the worker regardless of whether this browser is watching, so a failed
 * request is retried rather than treated as a failed materialization.
 */
export async function pollRunUntilTerminal(
  runId: string,
  onUpdate: (run: TabularOntologyRun) => void,
  options?: { intervalMs?: number; maxWaitMs?: number },
): Promise<TabularOntologyRun> {
  const intervalMs = options?.intervalMs ?? 15_000;
  const maxWaitMs = options?.maxWaitMs;
  const startedAt = Date.now();
  let consecutiveErrors = 0;

  for (;;) {
    try {
      const run = await getTabularMaterializationRun(runId);
      consecutiveErrors = 0;
      onUpdate(run);
      if (isTerminal(run)) return run;
    } catch (err) {
      consecutiveErrors += 1;
      // Give up watching only after repeated failures; the run itself is
      // unaffected and stays visible under Runs.
      if (consecutiveErrors >= 5) throw err;
    }
    if (maxWaitMs !== undefined && Date.now() - startedAt >= maxWaitMs) {
      throw new Error(
        defineSourceText(
          "Stopped watching before the materialization finished; the run is still active",
        ),
      );
    }
    await new Promise((resolve) => setTimeout(resolve, intervalMs));
  }
}
