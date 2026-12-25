import { describe, expect, it } from "vitest";

import type {
  ManagedPipelineDefinition,
  ManagedPipelineGraphNode,
} from "@/modules/pipelines/api";
import {
  dataTableIdsFromGraphNode,
  graphNodeOutputLabel,
  graphNodeOutputLabels,
  resolvedPipelineInputs,
} from "@/modules/pipelines/pipelineGraphInputs";

const definition = {
  id: "def-1",
  project_id: "project-1",
  name: "Contact Network",
  description: null,
  status: "active",
  active_version: 1,
  owner_id: null,
  retry_policy: {},
  freshness_policy: {},
  created_by: null,
  updated_by: null,
  created_at: "2026-05-21T00:00:00Z",
  updated_at: "2026-05-21T00:00:00Z",
  archived_at: null,
  triggers: [],
  nodes: [
    {
      id: "node-icloud",
      definition_id: "def-1",
      project_id: "project-1",
      node_key: "sync_icloud_contacts",
      node_type: "connector_sync",
      display_name: "iCloud Contacts",
      config: { connector_type: "icloud_contacts" },
      dependencies: [],
      position: {},
      enabled: true,
      created_at: "2026-05-21T00:00:00Z",
      updated_at: "2026-05-21T00:00:00Z",
    },
    {
      id: "node-firecrawl",
      definition_id: "def-1",
      project_id: "project-1",
      node_key: "sync_firecrawl",
      node_type: "connector_sync",
      display_name: "Firecrawl",
      config: {
        connector_type: "firecrawl",
        upstream_node_keys: ["sync_icloud_contacts"],
        input_bindings: [
          {
            upstream_node_key: "sync_icloud_contacts",
            asset_kind: "datatable",
            config_field: "seed_datatable_id",
          },
        ],
      },
      dependencies: [{ node_key: "sync_icloud_contacts" }],
      position: {},
      enabled: true,
      created_at: "2026-05-21T00:00:00Z",
      updated_at: "2026-05-21T00:00:00Z",
    },
  ],
} satisfies ManagedPipelineDefinition;

function graphNode(
  overrides: Partial<ManagedPipelineGraphNode>,
): ManagedPipelineGraphNode {
  return {
    node_key: "node",
    node_type: "connector_sync",
    display_name: "Node",
    enabled: true,
    config: {},
    asset_refs: [],
    last_run: null,
    declared_output: null,
    declared_inputs: [],
    upstream_node_key: null,
    upstream_node_keys: [],
    ...overrides,
  };
}

describe("pipeline graph input labels", () => {
  it("uses latest output DataTable names for connected runtime inputs", () => {
    const upstream = graphNode({
      node_key: "sync_icloud_contacts",
      display_name: "iCloud Contacts",
      declared_output: {
        asset_kind: "primitive_asset_bundle",
        asset_id: null,
        display_name: "Primitive assets synced by iCloud Contacts",
        column_count: null,
        role: null,
      },
      last_run: {
        output_assets: [
          {
            asset_kind: "datatable",
            asset_id: "table-contacts",
            metadata: {
              display_name: "iCloud Contacts",
              row_count: 253,
            },
          },
        ],
      },
    });
    const downstream = graphNode({
      node_key: "sync_firecrawl",
      upstream_node_keys: ["sync_icloud_contacts"],
    });

    const inputs = resolvedPipelineInputs({
      definition,
      node: definition.nodes[1],
      graphNode: downstream,
      graphNodesByKey: new Map([["sync_icloud_contacts", upstream]]),
    });

    expect(dataTableIdsFromGraphNode(upstream)).toEqual(["table-contacts"]);
    expect(graphNodeOutputLabel(upstream, definition.nodes[0])).toBe("iCloud Contacts");
    expect(inputs).toHaveLength(1);
    expect(inputs[0]).toMatchObject({
      upstreamNodeKey: "sync_icloud_contacts",
      outputLabel: "iCloud Contacts",
      outputLabels: ["iCloud Contacts"],
      tableIds: ["table-contacts"],
    });
  });

  it("keeps multi-table upstream outputs visible instead of leaking input keys", () => {
    const upstream = graphNode({
      node_key: "sync_finance",
      display_name: "Market feeds",
      last_run: {
        output_assets: [
          {
            asset_kind: "datatable",
            asset_id: "table-btc",
            metadata: { display_name: "BTC daily bars" },
          },
          {
            asset_kind: "datatable",
            asset_id: "table-eth",
            metadata: { display_name: "ETH daily bars" },
          },
          {
            asset_kind: "datatable",
            asset_id: "table-sol",
            metadata: { display_name: "SOL daily bars" },
          },
        ],
      },
    });

    expect(graphNodeOutputLabels(upstream)).toEqual([
      "BTC daily bars",
      "ETH daily bars",
      "SOL daily bars",
    ]);
    expect(graphNodeOutputLabel(upstream)).toBe("BTC daily bars, ETH daily bars +1 more");
  });
});
