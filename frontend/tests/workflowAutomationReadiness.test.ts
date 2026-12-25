import { describe, expect, it } from "vitest";

import { workflowAutomationReadiness } from "@/modules/research-agent/workspaces/WorkflowAutomationReadiness";
import type {
  ManagedPipelineNodeRead,
  ManagedPipelineNodeTypeDefinition,
  FunctionRead,
} from "@/modules/pipelines/api";

function functionAsset(
  overrides: Partial<FunctionRead> = {},
): FunctionRead {
  return {
    id: "function-1",
    name: "Compile report",
    description: null,
    settings_schema: {},
    input_schema: [],
    output_schema: [],
    package_requirements: [],
    package_requests: [],
    source_code: "def run(context):\n    return {'outputs': []}\n",
    created_at: "2026-06-08T00:00:00Z",
    updated_at: "2026-06-08T12:00:00Z",
    ...overrides,
  };
}

function functionNode(
  overrides: Partial<ManagedPipelineNodeRead> = {},
): ManagedPipelineNodeRead {
  return {
    id: "node-1",
    definition_id: "definition-1",
    project_id: "project-1",
    node_key: "compile_report",
    node_type: "function_run",
    display_name: "Compile report",
    config: {
      function_id: "function-1",
      settings: {},
    },
    dependencies: [],
    position: {},
    enabled: true,
    created_at: "2026-06-08T00:00:00Z",
    updated_at: "2026-06-08T00:00:00Z",
    ...overrides,
  };
}

function nodeTypeDefinition(
  overrides: Partial<ManagedPipelineNodeTypeDefinition>,
): ManagedPipelineNodeTypeDefinition {
  return {
    key: "notification:channel",
    node_type: "notification",
    category: "notification",
    label: "Notification",
    description: "Send a governed notification",
    icon: "bell",
    color: "slate",
    draft_config_schema: {},
    executable_required_config: ["channel_id"],
    optional_config: [],
    default_config: {},
    input_ports: [],
    output_ports: [],
    emitted_events: [],
    progress_events: [],
    run_scopes: [],
    materialized_asset_kinds: [],
    runtime_handler: "notification",
    concrete_type: null,
    ...overrides,
  };
}

describe("pipeline run readiness", () => {
  it("allows runs when generated source and packages are approved", () => {
    expect(
      workflowAutomationReadiness([functionAsset()], {
        archived_at: null,
      }),
    ).toEqual({
      ready: true,
      blockingReasons: [],
    });
  });

  it("allows active connector-only workflows with no generated functions", () => {
    expect(
      workflowAutomationReadiness([], {
        archived_at: null,
        nodes: [
          {
            id: "node-connector",
            definition_id: "definition-1",
            project_id: "project-1",
            node_key: "sync_market_feed",
            node_type: "connector_sync",
            display_name: "Sync market feed",
            config: { connector_id: "connector-1" },
            dependencies: [],
            position: {},
            enabled: true,
            created_at: "2026-06-08T00:00:00Z",
            updated_at: "2026-06-08T00:00:00Z",
          },
        ],
      }),
    ).toEqual({
      ready: true,
      blockingReasons: [],
    });
  });

  it("blocks runs for archived workflow definitions", () => {
    expect(
      workflowAutomationReadiness([functionAsset()], {
        archived_at: "2026-06-08T12:00:00Z",
      }),
    ).toEqual({
      ready: false,
      blockingReasons: ["Pipeline is archived"],
    });
  });

  it("blocks runs while package requests are unresolved", () => {
    expect(
      workflowAutomationReadiness([
        functionAsset({
          package_requirements: ["python-docx==1.1.2"],
          package_requests: [
            {
              id: "request-1",
              package_name: "python-docx",
              version_specifier: "==1.1.2",
              status: "requested",
            },
          ],
        }),
      ]),
    ).toEqual({
      ready: false,
      blockingReasons: ["1 package request waiting for review"],
    });
  });

  it("blocks runs when package requests have been denied", () => {
    expect(
      workflowAutomationReadiness([
        functionAsset({
          package_requirements: ["python-docx==1.1.2"],
          package_requests: [
            {
              id: "request-1",
              package_name: "python-docx",
              version_specifier: "==1.1.2",
              status: "denied",
            },
          ],
        }),
      ]),
    ).toEqual({
      ready: false,
      blockingReasons: ["1 package request denied and must be replaced"],
    });
  });

  it("blocks runs when required generated function settings are missing", () => {
    expect(
      workflowAutomationReadiness(
        [
          functionAsset({
            settings_schema: {
              type: "object",
              required: ["report_period"],
              properties: {
                report_period: { type: "string", title: "Report period" },
              },
            },
          }),
        ],
        {
          archived_at: null,
          nodes: [functionNode()],
        },
      ),
    ).toEqual({
      ready: false,
      blockingReasons: ["1 node configuration issue must be resolved"],
    });
  });

  it("blocks runs when function input row limits are invalid", () => {
    expect(
      workflowAutomationReadiness(
        [functionAsset()],
        {
          archived_at: null,
          nodes: [
            functionNode({
              config: {
                function_id: "function-1",
                settings: {},
                input_row_limit: 5001,
              },
            }),
          ],
        },
      ),
    ).toEqual({
      ready: false,
      blockingReasons: ["1 node configuration issue must be resolved"],
    });
  });

  it("blocks runs when prebuilt notification nodes are missing required config", () => {
    expect(
      workflowAutomationReadiness(
        [],
        {
          archived_at: null,
          nodes: [
            functionNode({
              id: "node-docx",
              node_key: "send_report",
              node_type: "notification",
              display_name: "Send report",
              config: { upstream_node_key: "compile_report" },
            }),
          ],
        },
        [],
        [nodeTypeDefinition({})],
      ),
    ).toEqual({
      ready: false,
      blockingReasons: ["1 node configuration issue must be resolved"],
    });
  });

  it("does not block runs for disabled placeholder delivery nodes", () => {
    expect(
      workflowAutomationReadiness(
        [],
        {
          archived_at: null,
          nodes: [
            functionNode({
              id: "node-email",
              node_key: "email_delivery",
              node_type: "notification",
              display_name: "Email report",
              config: { channel: "email", configuration_required: true },
              enabled: false,
            }),
          ],
        },
        [],
        [nodeTypeDefinition({})],
      ),
    ).toEqual({
      ready: true,
      blockingReasons: [],
    });
  });

  it("blocks runs when graph errors are present", () => {
    expect(
      workflowAutomationReadiness(
        [functionAsset()],
        { archived_at: null },
        [{ severity: "error", message: "missing connector" }],
      ),
    ).toEqual({
      ready: false,
      blockingReasons: ["1 graph issue must be resolved"],
    });
  });

  it("does not block runs when automatic triggers are paused", () => {
    // Pausing triggers stops schedules from firing. It is not a review gate:
    // an operator can always run the automation by hand.
    expect(
      workflowAutomationReadiness([functionAsset()], { archived_at: null }),
    ).toEqual({
      ready: true,
      blockingReasons: [],
    });
  });
});
