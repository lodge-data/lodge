import { expect, it } from "vitest";
import { concreteOutputAssets, concreteOutputPreview } from "./graphOutputs";
import type {
  ManagedPipelineGraphNode,
  ManagedPipelineRunNodeRead,
} from "../api";

it("keeps a saved graph table's run and index when the current run has withheld outputs", () => {
  const job = { asset_kind: "ingestion_job", asset_id: "job" };
  const table = {
    asset_kind: "datatable",
    asset_id: "table",
    display_name: "Teams",
  };
  const saved = {
    node_key: "ingest",
    last_run: { run_id: "producing-run", output_assets: [job, table] },
  } as unknown as ManagedPipelineGraphNode;
  const current = {
    run_id: "current-run",
    node_key: "ingest",
    output_assets: [],
  } as unknown as ManagedPipelineRunNodeRead;
  const visible = concreteOutputAssets(current, saved);
  expect(visible).toEqual([table]);
  expect(
    concreteOutputPreview(visible[0], "project", current, saved),
  ).toMatchObject({
    runId: "producing-run",
    nodeKey: "ingest",
    outputIndex: 1,
  });
});

it("keeps the original output index after visible outputs are sorted", () => {
  const table = { asset_kind: "datatable", asset_id: "table" };
  const run = {
    run_id: "run",
    node_key: "ingest",
    output_assets: [{ asset_kind: "ingestion_job" }, table],
  } as unknown as ManagedPipelineRunNodeRead;
  expect(
    concreteOutputPreview(
      concreteOutputAssets(run, null)[0],
      "project",
      run,
      null,
    ),
  ).toMatchObject({ runId: "run", outputIndex: 1 });
});
