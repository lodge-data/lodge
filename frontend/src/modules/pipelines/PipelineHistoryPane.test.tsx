import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { WorkflowViewedRunBanner } from "@/modules/research-agent/workspaces/WorkflowViewedRunBanner";
import { PipelineHistoryPane } from "./PipelineHistoryPane";
import type { ManagedPipelineRunRead } from "./api";

const run: ManagedPipelineRunRead = {
  id: "old-run",
  definition_id: "pipeline",
  project_id: "project",
  project_branch_id: null,
  trigger_id: null,
  run_key: "old-run",
  definition_version: 1,
  trigger_reason: "manual",
  status: "succeeded",
  actor_id: null,
  service_identity: null,
  input_fingerprints: {},
  output_assets: [],
  aggregate_counts: {},
  terminal_error_summary: null,
  started_at: null,
  completed_at: null,
  created_at: "2026-10-23T00:00:00Z",
  updated_at: "2026-10-23T00:00:00Z",
  nodes: [],
  content_withheld: true,
};

const definition = { active_version: 1, triggers: [] };
const personName = () => null;

describe("preserved pipeline history", () => {
  it("explains withheld results both in the list and when viewing a past run", () => {
    for (const markup of [
      renderToStaticMarkup(
        <PipelineHistoryPane runs={[run]} definition={definition}
        personName={personName} onPick={() => {}} />,
      ),
      renderToStaticMarkup(
        <WorkflowViewedRunBanner run={run} onBackToLatest={() => {}} />,
      ),
    ]) {
      expect(markup).toContain(
        "Saved results are unavailable with your current access.",
      );
      expect(markup).toContain("Run this pipeline again for new results.");
      expect(markup).toContain("succeeded");
    }
  });

  it("says an access refresh hides results for now, without asking for a rerun", () => {
    const refreshing = {
      ...run,
      status: "failed",
      content_withheld_reason: "access_refreshing" as const,
      terminal_error_summary:
        "Step map_records failed. Its error details are withheld because access to the pipeline's tables is being recalculated.",
    };
    for (const markup of [
      renderToStaticMarkup(
        <PipelineHistoryPane runs={[refreshing]} definition={definition}
        personName={personName} onPick={() => {}} />,
      ),
      renderToStaticMarkup(
        <WorkflowViewedRunBanner run={refreshing} onBackToLatest={() => {}} />,
      ),
    ]) {
      expect(markup).toContain(
        "Access to this pipeline&#x27;s tables is being recalculated.",
      );
      expect(markup).not.toContain("Saved results are unavailable");
      expect(markup).not.toContain("Run this pipeline again");
    }
  });

  it("keeps ordinary authorized history free of the withheld notice", () => {
    const markup = renderToStaticMarkup(
      <PipelineHistoryPane
        runs={[{ ...run, content_withheld: false }]}
        definition={definition}
        personName={personName}
        onPick={() => {}}
      />,
    );
    expect(markup).not.toContain("Saved results are unavailable");
  });

  it("notes tables a succeeded run brought in that are not on the Data Map yet", () => {
    const markup = renderToStaticMarkup(
      <PipelineHistoryPane
        runs={[
          {
            ...run,
            content_withheld: false,
            aggregate_counts: { ontology_unmapped_tables: 9 },
          },
        ]}
        definition={definition}
        personName={personName}
        onPick={() => {}}
      />,
    );
    expect(markup).toContain("9 tables aren&#x27;t on the Data Map yet.");
    expect(markup).toContain("succeeded");
  });

  it("notes documents a succeeded run brought in that are not set up yet", () => {
    const markup = renderToStaticMarkup(
      <PipelineHistoryPane
        runs={[
          {
            ...run,
            content_withheld: false,
            aggregate_counts: {
              ontology_unmapped_tables: 9,
              ontology_unconfigured_documents: 3,
            },
          },
        ]}
        definition={definition}
        personName={personName}
        onPick={() => {}}
      />,
    );
    expect(markup).toContain("9 tables aren&#x27;t on the Data Map yet.");
    expect(markup).toContain(
      "3 documents aren&#x27;t set up for the Data Map yet.",
    );
  });
});
