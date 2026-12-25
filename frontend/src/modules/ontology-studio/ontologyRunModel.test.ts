import { describe, expect, it } from "vitest";

import type { ExtractionBatchRead } from "@/modules/admin/ontologyCompleteness/extractionBatchApi";
import type { ProjectionRunListItem } from "@/modules/admin/ontologyProjectionRuns/types";
import type { ProjectTabularOntologyRun } from "@/modules/tabular-ontology/api";

import {
  buildOntologyRuns,
  isOntologyRunActive,
  ontologyRunNeedsAttention,
} from "./ontologyRunModel";

describe("ontology run model", () => {
  it.each(["statement_timeout_retry", "lock_contention_retry"])(
    "does not present previous %s error as the active failure",
    (retryKey) => {
      const prior = {
        reason: "Database statement timed out; retry queued",
        error: "exact SQL error",
      };
      const run = materialization({
        status: "running",
        error: `${prior.reason}\n${prior.error}`,
        execution_options: { [retryKey]: prior },
      });
      const item = () =>
        buildOntologyRuns({
          extractions: [],
          projections: [],
          materializations: [run],
        })[0];
      expect(item().error).toBeNull();
      run.error = "different current error";
      expect(item().error).toBe("different current error");
      run.status = "failed";
      run.error = `${prior.reason}\n${prior.error}`;
      expect(item().error).toBe(run.error);
    },
  );

  it("shows a queued admission reason as waiting context instead of a problem", () => {
    const value = materialization({ status: "queued", error: null });
    value.health.blocked_reason = "Waiting for worker update";
    const [run] = buildOntologyRuns({
      extractions: [],
      projections: [],
      materializations: [value],
    });
    expect(run.progress.detail).toBe("Waiting for worker update");
    expect(run.error).toBeNull();
    value.error = "Source unavailable";
    expect(
      buildOntologyRuns({
        extractions: [],
        projections: [],
        materializations: [value],
      })[0].error,
    ).toBe("Source unavailable");
  });

  it.each([false, true])(
    "distinguishes unstamped terminal outputs: %s",
    (stamped) => {
      const [run] = buildOntologyRuns({
        extractions: [],
        materializations: [],
        projections: [
          projection({ status: "failed", counts_stamped: stamped }),
        ],
      });
      expect(run.progress.detail).toBe(
        stamped ? null : "Output counts not finalized",
      );
      expect(run.status).toBe("failed");
    },
  );

  it("collapses child projections into their materialization", () => {
    const runs = buildOntologyRuns({
      extractions: [],
      materializations: [materialization({ status: "failed" })],
      projections: [
        projection({
          id: "orphaned-child",
          status: "running",
          projector: {
            ...projection().projector,
            projector_id: "tabular_entity_projector:mapping-1",
            projector_key: "tabular_entity_projector",
          },
          source: {
            ...projection().source,
            source_materialization_id: "materialization-1",
          },
        }),
      ],
    });

    expect(runs).toHaveLength(1);
    expect(runs[0]).toMatchObject({
      key: "materialization:materialization-1",
      kind: "materialization",
      status: "failed",
    });
  });

  it("keeps top-level extraction and independent projection runs", () => {
    const runs = buildOntologyRuns({
      extractions: [extraction()],
      materializations: [],
      projections: [projection()],
    });

    expect(runs.map((run) => run.kind).sort()).toEqual([
      "extraction",
      "projection",
    ]);
  });

  it("classifies live and attention states explicitly", () => {
    expect(isOntologyRunActive("running")).toBe(true);
    expect(isOntologyRunActive("paused")).toBe(true);
    expect(isOntologyRunActive("completed")).toBe(false);
    expect(ontologyRunNeedsAttention("failed")).toBe(true);
    expect(ontologyRunNeedsAttention("stalled")).toBe(true);
    expect(ontologyRunNeedsAttention("cancelled")).toBe(false);
  });
});

function extraction(
  overrides: Partial<ExtractionBatchRead> = {},
): ExtractionBatchRead {
  return {
    id: "extraction-1",
    project_id: "project-1",
    status: "completed",
    scope_kind: "all",
    config: {
      concurrency: 4,
      chunk_size_tokens: 6000,
      rate_limit_stop: 0,
      project_relationships: true,
    },
    total_documents: 10,
    succeeded: 10,
    failed: 0,
    skipped: 0,
    processed: 10,
    rate_limit_hits: 0,
    last_error: null,
    started_at: "2026-08-26T12:00:00Z",
    completed_at: "2026-08-26T12:01:00Z",
    heartbeat_at: "2026-08-26T12:01:00Z",
    created_at: "2026-08-26T12:00:00Z",
    updated_at: "2026-08-26T12:01:00Z",
    progress: 1,
    throughput_per_min: 10,
    eta_seconds: 0,
    ...overrides,
  };
}

function materialization(
  overrides: Partial<ProjectTabularOntologyRun> = {},
): ProjectTabularOntologyRun {
  return {
    id: "materialization-1",
    project_id: "project-1",
    datatable_id: "table-1",
    mapping_id: "mapping-1",
    source_transaction_id: null,
    schema_fingerprint: "fingerprint",
    status: "completed",
    started_at: "2026-08-26T11:00:00Z",
    completed_at: "2026-08-26T11:10:00Z",
    row_count: 100,
    entity_count: 100,
    relationship_count: 0,
    failed_row_count: 0,
    failures: [],
    stage: "completed",
    rows_processed: 100,
    rows_total: 100,
    error: null,
    lease_expires_at: null,
    cancel_requested_at: null,
    execution_options: {},
    health: {
      phase: "completed",
      stalled: false,
      lease_live: false,
      seconds_since_progress: 0,
      seconds_since_heartbeat: 0,
      deadline_at: null,
      seconds_remaining: null,
      attempt_count: 1,
      max_attempts: 5,
      blocked_reason: null,
      failure_kind: null,
      work_units_done: 100,
      work_units_total: 100,
      work_unit: "rows",
    },
    mapping_name: "Players mapping",
    datatable_name: "Players",
    ...overrides,
  };
}

function projection(
  overrides: Partial<ProjectionRunListItem> = {},
): ProjectionRunListItem {
  return {
    id: "projection-1",
    project_id: "project-1",
    source: {
      asset_kind: "document",
      asset_id: "document-1",
      label: "Scouting report",
      source_materialization_id: null,
      source_locator: null,
    },
    policy_id: null,
    trigger_kind: "manual",
    projector: {
      projector_id: "document_entity_projector",
      projector_key: "document_entity_projector",
      label: "Document entities",
      stage: null,
      target_asset_key: null,
      description: null,
    },
    status: "completed",
    stages_compact: { entity_projection: "completed" },
    counts: {
      canonical_entities: 3,
      canonical_relationships: 0,
      entity_contributions: 3,
      relationship_contributions: 0,
      property_provenance: 0,
      entity_profiles: 0,
      proposals: {},
    },
    counts_stamped: true,
    funnel: {
      records_extracted: null,
      records_parsed: null,
      entities_bound: null,
      entities_unbound: null,
      relations_parsed: null,
      edges_created: null,
    },
    failure_summary: null,
    started_at: "2026-08-26T10:00:00Z",
    completed_at: "2026-08-26T10:01:00Z",
    duration_seconds: 60,
    ...overrides,
  };
}
