import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import type { AdminConnector } from "@/api/types";
import type {
  ManagedPipelineDefinition,
  ManagedPipelineRunNodeRead,
} from "@/modules/pipelines/api";
import { ConnectorInspectorSyncSection } from "@/modules/pipelines/inspectors/ConnectorInspectorSyncSection";
import { RunNodeFailureDetails } from "@/modules/pipelines/inspectors/RunNodeFailureDetails";
import { hasSettingsFix } from "@/api/planRefusal";
import { AISettingsAction } from "./AISettingsAction";

const SETTINGS_LINK = 'href="/admin/ai"';

function runNode(
  overrides: Partial<ManagedPipelineRunNodeRead> = {},
): ManagedPipelineRunNodeRead {
  return {
    id: "node-id",
    run_id: "run-id",
    definition_id: "definition-id",
    project_id: "project-id",
    node_id: null,
    node_key: "agent",
    node_type: "agent_run",
    status: "failed",
    attempt_count: 1,
    input_fingerprints: {},
    output_assets: [],
    counts: {},
    error_samples: [],
    skipped_reason: null,
    started_at: null,
    completed_at: null,
    created_at: "2026-11-08T00:00:00Z",
    updated_at: "2026-11-08T00:00:00Z",
    ...overrides,
  };
}

function connector(overrides: Partial<AdminConnector> = {}): AdminConnector {
  return {
    id: "connector-id",
    project_id: "project-id",
    project_name: "Project",
    connector_type: "firecrawl",
    display_name: "Web",
    status: "error",
    last_sync_at: null,
    consecutive_failures: 1,
    last_error_at: null,
    last_error_kind: "unknown",
    last_error_message: "Connector sync failed: unknown -- connect your own AI",
    last_error_code: null,
    config_json: null,
    last_sync_summary: null,
    created_at: "2026-11-08T00:00:00Z",
    ...overrides,
  };
}

function renderSyncSection(row: AdminConnector): string {
  return renderToStaticMarkup(
    <ConnectorInspectorSyncSection
      connector={row}
      definition={{ project_id: "project-id" } as ManagedPipelineDefinition}
      savingAny={false}
      purgingData={false}
      onPurgeConnectorData={() => undefined}
    />,
  );
}

describe("AISettingsAction", () => {
  it("links to AI settings for ai_not_configured", () => {
    const markup = renderToStaticMarkup(
      <AISettingsAction errorCode="ai_not_configured" />,
    );

    expect(markup).toContain(SETTINGS_LINK);
    expect(markup).toContain("Open AI settings");
  });

  it.each([null, undefined, "stale_revision"])(
    "renders nothing for code %s",
    (code) => {
      expect(renderToStaticMarkup(<AISettingsAction errorCode={code} />)).toBe(
        "",
      );
    },
  );
});

describe("job failure views", () => {
  it("offers AI settings on a failed step whose code is ai_not_configured", () => {
    const markup = renderToStaticMarkup(
      <RunNodeFailureDetails
        runNode={runNode({
          error_code: "ai_not_configured",
          error_samples: [
            {
              message: "Connect your own AI model in AI settings.",
              error_code: "ai_not_configured",
            },
          ],
        })}
      />,
    );

    expect(markup).toContain(SETTINGS_LINK);
    expect(markup).toContain("Connect your own AI model in AI settings.");
  });

  it("keeps the action when status reads omit the step's samples", () => {
    const markup = renderToStaticMarkup(
      <RunNodeFailureDetails
        runNode={runNode({
          error_code: "ai_not_configured",
          error_samples: [],
        })}
      />,
    );

    expect(markup).toContain(SETTINGS_LINK);
  });

  it("does not offer AI settings for other step failures", () => {
    const markup = renderToStaticMarkup(
      <RunNodeFailureDetails
        runNode={runNode({ error_samples: [{ message: "boom" }] })}
      />,
    );

    expect(markup).toContain("boom");
    expect(markup).not.toContain(SETTINGS_LINK);
  });

  it("offers AI settings under a connector's last sync error with the code", () => {
    const markup = renderSyncSection(
      connector({
        last_error_code: "ai_not_configured",
      }),
    );

    expect(markup).toContain(SETTINGS_LINK);
  });

  it("does not offer AI settings under other connector errors", () => {
    expect(renderSyncSection(connector())).not.toContain(SETTINGS_LINK);
  });
});

describe("a Free organization that used this month's AI", () => {
  it("offers its own AI key and an upgrade instead of AI settings", () => {
    const markup = renderToStaticMarkup(
      <AISettingsAction errorCode="free_ai_limit_reached" />,
    );

    expect(markup).toMatch(/href="\/admin\/ai"[^>]*>Use your own AI key</);
    expect(markup).toMatch(/href="\/admin\/billing-usage"[^>]*>Upgrade</);
    expect(markup).not.toContain("Open AI settings");
  });

  it("offers both on a failed step with that code", () => {
    const markup = renderToStaticMarkup(
      <RunNodeFailureDetails
        runNode={runNode({
          error_code: "free_ai_limit_reached",
          error_samples: [
            {
              message:
                "Your free workspace used this month's AI. Connect your own AI key or upgrade to keep going.",
              error_code: "free_ai_limit_reached",
            },
          ],
        })}
      />,
    );

    expect(markup).toContain("Use your own AI key");
    expect(markup).toContain("Upgrade");
    expect(markup).toContain("Your free workspace used this month");
  });

  it("counts as a failure fixed in settings", () => {
    expect(hasSettingsFix("free_ai_limit_reached")).toBe(true);
    expect(hasSettingsFix("ai_not_configured")).toBe(true);
    expect(hasSettingsFix("stale_revision")).toBe(false);
    expect(hasSettingsFix(null)).toBe(false);
  });
});
