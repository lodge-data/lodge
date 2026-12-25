import { describe, expect, it } from "vitest";

import type {
  ManagedPipelineAssetLineageEdge,
  ManagedPipelineGraphNode,
} from "@/modules/pipelines/api";
import { nodeAssetLineageLines } from "@/modules/research-agent/workspaces/WorkflowAutomationProvenanceModel";

describe("pipeline node provenance", () => {
  it("describes direct lineage edges for concrete run outputs", () => {
    const graphNode = {
      node_key: "render_report",
      node_type: "function_run",
      display_name: "Render report",
      enabled: true,
      config: {},
      asset_refs: [],
      declared_output: null,
      declared_inputs: [],
      upstream_node_key: null,
      upstream_node_keys: [],
      last_run: {
        output_assets: [
          {
            asset_kind: "document_workspace",
            asset_id: "document-workspace-1",
            role: "generated_docx",
          },
        ],
      },
    } satisfies ManagedPipelineGraphNode;
    const edges = [
      {
        id: "edge-1",
        upstream_kind: "datatable",
        upstream_id: "datatable-1",
        downstream_kind: "document_workspace",
        downstream_id: "document-workspace-1",
        edge_type: "derived_from",
        edge_metadata: {},
      },
    ] satisfies ManagedPipelineAssetLineageEdge[];

    expect(nodeAssetLineageLines(graphNode, edges)).toEqual([
      "document workspace is derived from upstream datatable.",
    ]);
  });
});
