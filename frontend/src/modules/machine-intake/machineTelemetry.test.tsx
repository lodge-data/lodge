import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";

import { LiveSourceLine } from "@/modules/pipelines/pipelineCanvas/LiveSourceLine";
import { nodeTypeDisplayLabel } from "@/modules/pipelines/pipelineCanvas/graphModel";
import {
  isLiveRunNode,
  markLive,
  type PipelineOutputPreview,
} from "@/modules/pipelines/pipelineOutputPreviews";
import type {
  ManagedPipelineNodeRead,
  ManagedPipelineNodeTypeDefinition,
} from "@/modules/pipelines/api";
import {
  APPLY_MAPPING_NODE_KEY,
  nodeTypeDefinitionForNode,
} from "@/modules/pipelines/pipelineDetailHelpers";
import {
  liveCountsOf,
  rejectionReason,
  rejectionsByCount,
  type IntakeHealth,
} from "./api";

const health: IntakeHealth = {
  status: "healthy",
  detail: "Receiving messages.",
  transport: "https_push",
  token_prefix: "mti_abc123",
  connection_state: "not_configured",
  last_message_at: new Date().toISOString(),
  last_flush_at: null,
  last_connected_at: null,
  last_error: null,
  last_error_at: null,
  messages_received: 1250,
  messages_accepted: 1200,
  messages_duplicate: 10,
  messages_ignored: 30,
  messages_rejected: 10,
  rejection_counts: { no_matching_stream: 30, payload_not_json: 10 },
};

describe("live run node counts", () => {
  it("reads the health and window a live source reports", () => {
    const counts = {
      live_health: health,
      live_window: { messages_read: 12, rows_appended: 9 },
    };
    expect(liveCountsOf(counts)).toEqual({
      health,
      window: { messages_read: 12, rows_appended: 9 },
    });
  });

  it("ignores counts from ordinary steps", () => {
    expect(liveCountsOf({ row_count: 3 })).toEqual({
      health: null,
      window: null,
    });
    expect(liveCountsOf(null)).toEqual({ health: null, window: null });
  });
});

describe("live table previews", () => {
  const table: PipelineOutputPreview = {
    kind: "table",
    label: "Machine readings",
    href: null,
    asset: { asset_kind: "datatable", asset_id: "t1" },
    rowCount: 5,
    rows: [],
    columns: [],
    truncated: false,
  };

  it("marks a table from a live run as live", () => {
    const live = { counts: { stream_window: 4 } };
    expect(isLiveRunNode(live)).toBe(true);
    expect(markLive(table, isLiveRunNode(live))?.live).toBe(true);
  });

  it("leaves a batch run's table and every document unchanged", () => {
    expect(isLiveRunNode({ counts: { row_count: 5 } })).toBe(false);
    expect(markLive(table, false)?.live).toBeUndefined();
    const document = { ...table, kind: "document" as const };
    expect(markLive(document, true)?.live).toBeUndefined();
  });
});

describe("rejection reasons", () => {
  it("lists every reason, largest first, in plain language", () => {
    expect(rejectionsByCount(health.rejection_counts)).toEqual([
      ["no_matching_stream", 30],
      ["payload_not_json", 10],
    ]);
    expect(rejectionReason("payload_not_json")).toMatchObject({
      defaultMessage: "Message was not valid JSON",
    });
    expect(rejectionReason("vendor_specific_code")).toBe(
      "vendor_specific_code",
    );
  });
});

describe("canvas", () => {
  it("shows a live source's health, message age and window on its card", () => {
    const markup = renderToStaticMarkup(
      <LiveSourceLine
        counts={{
          live_health: health,
          live_window: { messages_read: 12, rows_appended: 9 },
        }}
      />,
    );
    expect(markup).toContain("Receiving");
    expect(markup).toContain("+9 rows last window");
    expect(markup).toContain("stored");
    expect(markup).toContain("<time");
  });

  it("renders nothing for a step that is not a live source", () => {
    expect(renderToStaticMarkup(<LiveSourceLine counts={{}} />)).toBe("");
  });

  it("names the mapping step Map into ontology", () => {
    const node = {
      node_key: "map_into_ontology",
      node_type: "datatable_materialization",
      config: { mode: "apply_mapping" },
    } as unknown as ManagedPipelineNodeRead;
    const nodeTypes = [
      { key: "datatable:materialize", node_type: "datatable_materialization" },
      {
        key: APPLY_MAPPING_NODE_KEY,
        node_type: "datatable_materialization",
        label: "Map into ontology",
      },
    ] as unknown as ManagedPipelineNodeTypeDefinition[];
    const definitionOf = (item: ManagedPipelineNodeRead) =>
      nodeTypeDefinitionForNode({
        node: item,
        nodeTypes,
        connectors: [],
        transforms: [],
      });
    expect(definitionOf(node)?.key).toBe(APPLY_MAPPING_NODE_KEY);
    expect(nodeTypeDisplayLabel(node, null, null, definitionOf(node))).toBe(
      "Map into ontology",
    );
    const plain = { ...node, config: {} } as ManagedPipelineNodeRead;
    expect(definitionOf(plain)?.key).toBe("datatable:materialize");
    expect(nodeTypeDisplayLabel(plain, null, null, definitionOf(plain))).toBe(
      "Datatable materialization",
    );
  });
});
