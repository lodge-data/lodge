import { describe, expect, it } from "vitest";

import {
  sourceChain,
  summarizeAutomation,
} from "@/modules/research-agent/workspaces/WorkflowAutomationInfoModel";
import type {
  ManagedPipelineDefinition,
  ManagedPipelineGraph,
  ManagedPipelineRunRead,
  FunctionRead,
} from "@/modules/pipelines/api";

function definition(): ManagedPipelineDefinition {
  return {
    id: "definition-1",
    project_id: "project-1",
    workspace_kind: "workflow_automation",
    name: "Audit pipeline",
    description: null,
    status: "active",
    active_version: 3,
    nodes: [
      {
        id: "node-1",
        definition_id: "definition-1",
        project_id: "project-1",
        node_key: "sync_claims",
        node_type: "connector_sync",
        display_name: "Sync claims",
        config: { connector_id: "connector-1" },
        dependencies: [],
        position: {},
        enabled: true,
        created_at: "2026-06-08T00:00:00Z",
        updated_at: "2026-06-08T00:00:00Z",
      },
      {
        id: "node-2",
        definition_id: "definition-1",
        project_id: "project-1",
        node_key: "compile_report",
        node_type: "function_run",
        display_name: "Compile report",
        config: { function_id: "function-1" },
        dependencies: [{ node_key: "sync_claims" }],
        position: {},
        enabled: true,
        created_at: "2026-06-08T00:00:00Z",
        updated_at: "2026-06-08T00:00:00Z",
      },
      {
        id: "node-3",
        definition_id: "definition-1",
        project_id: "project-1",
        node_key: "send_packet",
        node_type: "notification",
        display_name: "Send packet",
        config: {},
        dependencies: [{ node_key: "compile_report" }],
        position: {},
        enabled: true,
        created_at: "2026-06-08T00:00:00Z",
        updated_at: "2026-06-08T00:00:00Z",
      },
    ],
    triggers: [
      {
        id: "trigger-1",
        definition_id: "definition-1",
        project_id: "project-1",
        trigger_key: "manual",
        trigger_type: "manual",
        display_name: "Manual run",
        config: {},
        enabled: true,
        next_fire_at: null,
        created_at: "2026-06-08T00:00:00Z",
        updated_at: "2026-06-08T00:00:00Z",
      },
    ],
    created_at: "2026-06-08T00:00:00Z",
    updated_at: "2026-06-08T00:00:00Z",
  };
}

function functionAsset(): FunctionRead {
  return {
    id: "function-1",
    name: "Compile report",
    description: null,
    settings_schema: {},
    input_schema: [],
    output_schema: [],
    package_requirements: ["python-docx==1.1.2"],
    package_requests: [
      {
        id: "request-1",
        package_name: "python-docx",
        version_specifier: "==1.1.2",
        status: "requested",
      },
    ],
    source_code: "def run(context):\n    return {'outputs': []}\n",
    created_at: "2026-06-08T00:00:00Z",
    updated_at: "2026-06-08T00:00:00Z",
  };
}

describe("pipeline info page summary", () => {
  it("summarizes governance boundaries and pending package access", () => {
    const summary = summarizeAutomation(definition(), [functionAsset()], [
      {
        id: "run-1",
        definition_id: "definition-1",
        definition_version: 3,
        project_id: "project-1",
        status: "running",
        trigger_key: "manual",
        trigger_reason: "manual",
        run_key: "run-key",
        started_at: "2026-06-08T12:00:00Z",
        completed_at: null,
        created_at: "2026-06-08T12:00:00Z",
        updated_at: "2026-06-08T12:00:00Z",
      } satisfies ManagedPipelineRunRead,
    ]);

    expect(summary.sourceBoundary).toBe("1 governed connector step");
    expect(summary.codeBoundary).toBe(
      "1 generated function step using run(context)",
    );
    expect(summary.writebackBoundary).toBe(
      "1 prebuilt writeback/output step",
    );
    expect(summary.packageAccess).toBe("1 package request waiting for review");
    expect(summary.latestRun).toContain("running at");
  });

  it("summarizes connector and datatable materialization workflows without generated code", () => {
    const base = definition();
    const summary = summarizeAutomation(
      {
        ...base,
        nodes: [
          {
            ...base.nodes[0],
            node_key: "sync_market_feed",
            display_name: "Sync market feed",
          },
          {
            id: "node-output",
            definition_id: "definition-1",
            project_id: "project-1",
            node_key: "publish_rows",
            node_type: "datatable_materialization",
            display_name: "Publish rows",
            config: { upstream_node_key: "sync_market_feed" },
            dependencies: [{ node_key: "sync_market_feed" }],
            position: {},
            enabled: true,
            created_at: "2026-06-08T00:00:00Z",
            updated_at: "2026-06-08T00:00:00Z",
          },
        ],
      },
      [],
      [],
    );

    expect(summary.sourceBoundary).toBe("1 governed connector step");
    expect(summary.codeBoundary).toBe("No generated code required");
    expect(summary.writebackBoundary).toBe(
      "1 prebuilt writeback/output step",
    );
    expect(summary.packageAccess).toBe("No pending package requests");
  });

  it("describes the source chain in plain language", () => {
    const graph = {
      asset_lineage_edges: [
        {
          id: "edge-1",
          upstream_kind: "conversation",
          upstream_id: "conversation-1",
          downstream_kind: "workflow_automation",
          downstream_id: "definition-1",
          edge_type: "generated_from",
          edge_metadata: { generated_workflow: true },
        },
        {
          id: "edge-2",
          upstream_kind: "document",
          upstream_id: "document-1",
          downstream_kind: "workflow_automation",
          downstream_id: "definition-1",
          edge_type: "inspired_by",
          edge_metadata: {
            context_asset: true,
            context_asset_display_name: "Prior audit report.pdf",
            context_asset_summary: "Uploaded audit template",
            context_asset_source: "research_composer_upload",
          },
        },
      ],
      nodes: [
        {
          node_key: "compile_report",
          declared_output: {
            asset_kind: "document",
            asset_id: null,
            display_name: "Audit packet",
            role: "output",
          },
        },
      ],
    } as ManagedPipelineGraph;

    expect(sourceChain(definition(), graph)).toEqual([
      "Generated by the agent from this chat conversation.",
      "Prior audit report.pdf from a chat upload informed this pipeline: Uploaded audit template.",
      "Sync claims ingests data through a configured Lodge connector.",
      "Compile report transforms upstream data with generated, audited Python code.",
      "Send packet writes or sends the workflow output through prebuilt Lodge handling.",
    ]);
  });
});
