import { describe, expect, it } from "vitest";
import {
  dependentNodeKeys,
  downstreamTransformAttachmentsForConnector,
  pipelineNodeRemovalSpecs,
  pipelineNodeToSpec,
  type ManagedPipelineDefinition,
  type ManagedPipelineNodeRead,
} from "../src/modules/pipelines/api";
import type { TransformSummary } from "../src/modules/transforms/api";

function node(
  overrides: Partial<ManagedPipelineNodeRead>,
): ManagedPipelineNodeRead {
  return {
    id: `${overrides.node_key ?? "node"}-id`,
    definition_id: "definition-1",
    project_id: "project-1",
    node_key: "node",
    node_type: "connector_sync",
    display_name: "Node",
    config: {},
    dependencies: [],
    position: {},
    enabled: true,
    created_at: "2026-05-14T00:00:00Z",
    updated_at: "2026-05-14T00:00:00Z",
    ...overrides,
  };
}

function definition(
  nodes: ManagedPipelineNodeRead[],
): ManagedPipelineDefinition {
  return {
    id: "definition-1",
    project_id: "project-1",
    name: "Gmail downstream transforms",
    status: "active",
    active_version: 3,
    description: null,
    owner_id: null,
    retry_policy: {},
    freshness_policy: {},
    created_by: null,
    updated_by: null,
    created_at: "2026-05-14T00:00:00Z",
    updated_at: "2026-05-14T00:00:00Z",
    archived_at: null,
    nodes,
    triggers: [],
  };
}

const transform: TransformSummary = {
  id: "transform-1",
  project_id: "project-1",
  display_name: "F5Bot metadata",
  description: null,
  kind: "python",
  source_code: "",
  inputs: [],
  output_asset_kind: null,
  output_asset_id: null,
  version: 1,
  created_by: null,
  created_at: "2026-05-14T00:00:00Z",
  updated_at: "2026-05-14T00:00:00Z",
  archived_at: null,
  schedule_cron: null,
  auto_rerun_on_upstream: false,
  last_run_at: null,
  published_version_id: null,
  published_at: null,
  published_by: null,
};

describe("downstream transform pipeline helpers", () => {
  it("finds transform nodes attached to a connector sync node", () => {
    const attachments = downstreamTransformAttachmentsForConnector(
      [
        definition([
          node({
            node_key: "sync_gmail",
            config: { connector_id: "connector-1" },
          }),
          node({
            node_key: "run_f5bot",
            node_type: "transform_run",
            display_name: "Old name",
            config: { transform_id: "transform-1", published_only: true },
            dependencies: [{ node_key: "sync_gmail" }],
          }),
        ]),
      ],
      "connector-1",
      [transform],
    );

    expect(attachments).toHaveLength(1);
    expect(attachments[0]).toMatchObject({
      definitionId: "definition-1",
      nodeKey: "run_f5bot",
      connectorNodeKey: "sync_gmail",
      transformId: "transform-1",
      transformName: "F5Bot metadata",
      publishedOnly: true,
      canRemove: true,
    });
  });

  it("blocks direct removal when another pipeline node depends on the transform", () => {
    const attachments = downstreamTransformAttachmentsForConnector(
      [
        definition([
          node({
            node_key: "sync_gmail",
            config: { connector_id: "connector-1" },
          }),
          node({
            node_key: "run_f5bot",
            node_type: "transform_run",
            config: { transform_id: "transform-1" },
            dependencies: [{ node_key: "sync_gmail" }],
          }),
          node({
            node_key: "quality_gate",
            node_type: "quality_check",
            config: { rule_id: "rule-1" },
            dependencies: [{ node_key: "run_f5bot" }],
          }),
        ]),
      ],
      "connector-1",
      [transform],
    );

    expect(attachments[0].canRemove).toBe(false);
    expect(attachments[0].dependentNodeKeys).toEqual(["quality_gate"]);
  });

  it("strips read-only node fields before updating a definition", () => {
    expect(
      pipelineNodeToSpec(
        node({
          node_key: "run_f5bot",
          node_type: "transform_run",
          display_name: "F5Bot metadata",
          config: { transform_id: "transform-1" },
          dependencies: [{ node_key: "sync_gmail" }],
          position: { x: 320, y: 0 },
        }),
      ),
    ).toEqual({
      node_key: "run_f5bot",
      node_type: "transform_run",
      display_name: "F5Bot metadata",
      config: { transform_id: "transform-1" },
      dependencies: [
        {
          node_key: "sync_gmail",
          required: true,
          on_failure: "stop_downstream",
          include_upstream: false,
        },
      ],
      position: { x: 320, y: 0 },
      enabled: true,
    });
  });

  it("builds update specs that remove a leaf transform node", () => {
    const sync = node({
      node_key: "sync_gmail",
      config: { connector_id: "connector-1" },
    });
    const transformNode = node({
      node_key: "run_f5bot",
      node_type: "transform_run",
      config: { transform_id: "transform-1" },
      dependencies: [{ node_key: "sync_gmail" }],
    });
    const specs = pipelineNodeRemovalSpecs(
      definition([sync, transformNode]),
      "run_f5bot",
    );

    expect(specs).toEqual([pipelineNodeToSpec(sync)]);
  });

  it("rejects removing a node with dependents", () => {
    const def = definition([
      node({
        node_key: "sync_gmail",
        config: { connector_id: "connector-1" },
      }),
      node({
        node_key: "run_f5bot",
        node_type: "transform_run",
        config: { transform_id: "transform-1" },
        dependencies: [{ node_key: "sync_gmail" }],
      }),
      node({
        node_key: "quality_gate",
        node_type: "quality_check",
        config: { rule_id: "rule-1" },
        dependencies: [{ node_key: "run_f5bot" }],
      }),
    ]);

    expect(dependentNodeKeys(def, "run_f5bot")).toEqual(["quality_gate"]);
    expect(() => pipelineNodeRemovalSpecs(def, "run_f5bot")).toThrow(
      "downstream nodes still depend on it: quality_gate",
    );
  });
});
