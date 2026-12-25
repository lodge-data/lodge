import { describe, expect, it } from "vitest";
import {
  buildTemplatePayload,
  missingTemplateRequirements,
  outputAssetLabel,
  outputHref,
  PIPELINE_TEMPLATES,
} from "../src/modules/pipelines/managedPipelineUi";

const projectId = "project-1";

function template(id: string) {
  const found = PIPELINE_TEMPLATES.find((candidate) => candidate.id === id);
  if (!found) throw new Error(`missing template ${id}`);
  return found;
}

describe("managed pipeline UI helpers", () => {
  it("requires a connector before building the live market data flow", () => {
    expect(
      missingTemplateRequirements(template("live_market_data"), {}),
    ).toEqual(["connectorIds"]);
    expect(
      missingTemplateRequirements(template("live_market_data"), {
        connectorId: "connector-1",
      }),
    ).toEqual([]);
  });

  it("builds live market data pipelines with manual and interval triggers", () => {
    const payload = buildTemplatePayload(
      "live_market_data",
      projectId,
      "Coinbase BTC",
      {
        connectorId: "coinbase-1",
        intervalMinutes: 5,
      },
    );

    expect(payload).toMatchObject({
      project_id: projectId,
      name: "Coinbase BTC",
      status: "active",
      nodes: [
        {
          node_key: "sync_market",
          node_type: "connector_sync",
          config: { connector_id: "coinbase-1" },
        },
      ],
    });
    expect(payload.triggers.map((trigger) => trigger.trigger_type)).toEqual([
      "manual",
      "interval",
      "connector_completion",
    ]);
    expect(payload.triggers[1].config).toMatchObject({
      interval_minutes: 5,
      jitter_seconds: 30,
    });
  });

  it("links run outputs to the canonical workspace surfaces", () => {
    expect(
      outputHref(projectId, { asset_kind: "datatable", asset_id: "table-1" }),
    ).toBe("/projects/project-1/tables/table-1/open");
    expect(
      outputHref(projectId, {
        asset_kind: "transform",
        asset_id: "transform-1",
      }),
    ).toBe(
      "/projects/project-1/research?workspace_kind=transform&workspace_id=transform-1",
    );
    expect(
      outputHref(projectId, {
        asset_kind: "tabular_ontology_mapping",
        asset_id: "mapping-1",
      }),
    ).toBe("/projects/project-1/workspace");
    expect(
      outputHref(projectId, {
        asset_kind: "ontology_projection_run",
        asset_id: "projection-1",
      }),
    ).toBe(
      "/admin/ontology-studio?project_id=project-1&section=extraction&tab=runs&run_id=projection-1",
    );
    expect(
      outputHref(projectId, { asset_kind: "entity_resolution_report" }),
    ).toBeNull();
  });

  it("labels ontology projection run outputs with the shared vocabulary", () => {
    expect(
      outputAssetLabel({
        asset_kind: "ontology_projection_run",
        asset_id: "12345678-aaaa-bbbb-cccc-123456789abc",
      }),
    ).toBe("Projection run: 12345678");
  });
});
