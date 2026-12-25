import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";

import {
  createTabularMappingPurgeRun,
  tabularEntityMappingId,
  type ProjectTabularOntologyRun,
} from "@/modules/tabular-ontology/api";

import { MaterializationDetails } from "./OntologyRunInspector";

function materialization(
  overrides: Partial<ProjectTabularOntologyRun> = {},
): ProjectTabularOntologyRun {
  return {
    id: "run-1",
    project_id: "project-1",
    datatable_id: "table-1",
    mapping_id: "11111111-1111-4111-8111-111111111111",
    source_transaction_id: null,
    schema_fingerprint: "schema",
    status: "failed",
    started_at: "2026-09-01T12:00:00Z",
    completed_at: "2026-09-01T12:05:00Z",
    row_count: 0,
    entity_count: 0,
    relationship_count: 0,
    failed_row_count: 0,
    failures: [],
    stage: "failed",
    rows_processed: 450_000,
    rows_total: 450_000,
    error: "connection closed",
    lease_expires_at: null,
    cancel_requested_at: null,
    execution_options: {},
    mapping_name: "Games",
    datatable_name: "games",
    health: {
      phase: "terminal",
      stalled: false,
      lease_live: false,
      seconds_since_progress: null,
      seconds_since_heartbeat: null,
      deadline_at: null,
      seconds_remaining: null,
      attempt_count: 2,
      max_attempts: 5,
      blocked_reason: null,
      failure_kind: "error",
      work_units_done: 0,
      work_units_total: null,
      work_unit: "stage",
    },
    ...overrides,
  };
}

describe("mapping purge workflow", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("does not misreport failed-run final output counters as zero", () => {
    const markup = renderToStaticMarkup(
      <MaterializationDetails run={materialization()} onChanged={vi.fn()} />,
    );

    expect(markup).toContain("Rows processed");
    expect(markup).toContain("450,000");
    expect(markup).toContain("Run did not finish");
    expect(markup).not.toContain("New entities");
    expect(markup).toContain("Mapping cleanup");
  });

  it("shows a failed run's counters when its ledger certified them", () => {
    const markup = renderToStaticMarkup(
      <MaterializationDetails
        run={materialization({
          row_count: 4_000,
          entity_count: 3_999,
          relationship_count: 12,
          execution_options: { committed_counts: { status: "ledger" } },
        })}
        onChanged={vi.fn()}
      />,
    );

    expect(markup).toContain("Rows committed");
    expect(markup).toContain("3,999");
    expect(markup).not.toContain("Run did not finish");
  });

  it("shows why a failed run's counters are unavailable instead of zeros", () => {
    const markup = renderToStaticMarkup(
      <MaterializationDetails
        run={materialization({
          row_count: null,
          entity_count: null,
          relationship_count: null,
          failed_row_count: null,
          counts_unavailable_reason: "scratch ledger is empty",
          execution_options: {
            committed_counts: {
              status: "unavailable",
              reason: "scratch ledger is empty",
            },
          },
        })}
        onChanged={vi.fn()}
      />,
    );

    expect(markup).toContain("Counts unavailable");
    expect(markup).toContain("scratch ledger is empty");
    expect(markup).not.toContain("Rows committed");
  });

  it("shows live cleanup counts without inventing pending phases", () => {
    const markup = renderToStaticMarkup(
      <MaterializationDetails
        run={materialization({
          status: "running",
          completed_at: null,
          stage: "cleaning_relationship_evidence",
          active_stage_started_at: "2026-09-07T03:00:00Z",
          execution_options: {
            stage_timings: {
              seconds: { "lookup.example": 10.125 },
              source: {
                cleanup_evidence_deleted: 543264,
                cleanup_relationships_deleted: 67288,
              },
            },
          },
        })}
        onChanged={vi.fn()}
      />,
    );
    expect(markup).toContain("Run in progress; final counts pending");
    expect(markup).not.toContain("Run did not finish");
    expect(markup).toContain("543,264");
    expect(markup).toContain("67,288");
    expect(markup).not.toContain("Refresh profiles");
    expect(markup).not.toContain("Pending");
    expect(markup).toContain("10.125s");
    expect(markup).toContain("Since work advanced");
    expect(markup).toContain("Since worker heartbeat");
  });

  it("does not label reused completed outputs as newly created", () => {
    const markup = renderToStaticMarkup(
      <MaterializationDetails
        run={materialization({
          status: "completed",
          stage: "completed",
          row_count: 1681,
          entity_count: 1681,
          relationship_count: 210,
        })}
        onChanged={vi.fn()}
      />,
    );
    expect(markup).toContain("Entities");
    expect(markup).toContain("Relationships");
    expect(markup).toContain("1,681");
    expect(markup).toContain("210");
    expect(markup).not.toContain("New entities");
    expect(markup).not.toContain("New relationships");
  });

  it("resolves only concrete tabular entity projectors to a mapping", () => {
    expect(
      tabularEntityMappingId(
        "tabular_entity_projector:11111111-1111-4111-8111-111111111111",
      ),
    ).toBe("11111111-1111-4111-8111-111111111111");
    expect(
      tabularEntityMappingId("document_entity_projector:source"),
    ).toBeNull();
    expect(
      tabularEntityMappingId("tabular_entity_projector:not-a-uuid"),
    ).toBeNull();
  });

  it("binds a destructive request to the exact reviewed preview", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ id: "purge-run" }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );
    vi.stubGlobal("fetch", fetchMock);

    await createTabularMappingPurgeRun("mapping-1", {
      dryRun: false,
      scope: "links",
      confirmMappingName: "Games",
      previewRunId: "preview-1",
    });

    const request = fetchMock.mock.calls[0]?.[1] as RequestInit;
    expect(JSON.parse(String(request.body))).toMatchObject({
      dry_run: false,
      scope: "links",
      confirm_mapping_name: "Games",
      preview_run_id: "preview-1",
    });
  });
});
