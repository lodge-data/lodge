import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

import type { ManagedPipelineRunNodeRead } from "../api";
import { PipelineRunSection } from "./ConnectorInspectorRunSection";

vi.mock("./RunNodeActivityDetails", () => ({ RunNodeActivityDetails: () => null }));
vi.mock("./PurgeNodeOutputsButton", () => ({ PurgeNodeOutputsButton: () => null }));

function runNode(counts: Record<string, unknown>): ManagedPipelineRunNodeRead {
  return {
    run_id: "run",
    node_key: "asana",
    node_type: "connector_sync",
    status: "running",
    counts,
    output_assets: [],
  } as unknown as ManagedPipelineRunNodeRead;
}

const streaming = {
  total_files: 4239,
  processed_files: 4239,
  skipped_files: 0,
  failed_files: 0,
  total_known: false,
};

describe("connector run counts", () => {
  it("says files so far while the source is still finding its total", () => {
    const markup = renderToStaticMarkup(
      <PipelineRunSection projectId="p" runNode={runNode(streaming)} />,
    );
    expect(markup).toContain("files so far");
    expect(markup).not.toContain(" of ");
  });

  it("shows processed of total once the total is final", () => {
    const counts = { ...streaming, processed_files: 100, total_known: true };
    const markup = renderToStaticMarkup(
      <PipelineRunSection projectId="p" runNode={runNode(counts)} />,
    );
    expect(markup).toContain(" of 4,239 files");
  });

  it("treats counts from before the flag existed as a known total", () => {
    const legacy: Record<string, unknown> = { ...streaming };
    delete legacy.total_known;
    const markup = renderToStaticMarkup(
      <PipelineRunSection projectId="p" runNode={runNode(legacy)} />,
    );
    expect(markup).toContain(" of 4,239 files");
  });
});
