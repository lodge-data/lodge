import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

vi.mock("@/modules/research-agent/InlineNetworkGraph", () => ({
  InlineNetworkGraph: () => <div data-network="true" />,
}));

vi.mock("@/modules/research-agent/inline-results", () => ({
  InlineChartResult: () => <div data-chart="true" />,
  InlineTableResult: () => <div data-table="true" />,
}));

vi.mock("@/modules/research-agent/RenderedPagesStrip", () => ({
  RenderedPagesStrip: () => <div data-rendered-pages="true" />,
}));

vi.mock("@/modules/agent-activity/AgentGoalPlanCards", () => ({
  AgentGoalCard: () => <div data-goal="true" />,
  AgentPlanCard: () => <div data-plan="true" />,
}));

import { renderChatActivityRichResult } from "@/modules/research-agent/ChatActivityRichResult";

describe("renderChatActivityRichResult", () => {
  it("renders generated workflow verification evidence without leaking IDs", () => {
    const html = renderToStaticMarkup(
      renderChatActivityRichResult({
        entry: {
          kind: "tool",
          id: "call-1",
          tool: "control_workflow_automation",
          isError: false,
          result: {
            render_hint: "pipeline_generated_workflow",
            command: {
              open_workspace: "workflow_automation",
              workspace_id: "definition-secret-id",
            },
            managed_pipeline: {
              definition_id: "definition-secret-id",
              name: "GLP-1 Market Pulse Alerts",
              status: "active",
              operator_message:
                "Active pipeline created with enabled triggers and an immediate verification run.",
              trigger_summary: { counts_by_type: { manual: 1, stream: 1 } },
            },
            verification_run: {
              id: "run-secret-id",
              status: "succeeded",
              test_run: true,
              nodes: [
                {
                  node_key: "quotes",
                  status: "succeeded",
                  outputs: [
                    {
                      asset_kind: "datatable",
                      display_name: "Raw quotes",
                      asset_id: "asset-secret-id",
                    },
                  ],
                },
                {
                  node_key: "market_stream_analytics",
                  status: "succeeded",
                  outputs: [
                    {
                      asset_kind: "datatable",
                      display_name: "Anomalies",
                      asset_id: "asset-secret-id-2",
                    },
                  ],
                },
              ],
            },
          },
        },
        onExpand: vi.fn(),
      }),
    );

    expect(html).toContain("GLP-1 Market Pulse Alerts");
    expect(html).toContain("Open pipeline");
    expect(html).toContain("Verification run");
    expect(html).toContain("succeeded");
    expect(html).toContain("2 steps");
    expect(html).toContain("2 outputs");
    expect(html).toContain("1 manual");
    expect(html).toContain("1 stream");
    expect(html).not.toContain("definition-secret-id");
    expect(html).not.toContain("run-secret-id");
    expect(html).not.toContain("asset-secret-id");
  });
});
