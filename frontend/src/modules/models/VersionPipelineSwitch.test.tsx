import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

import type { ModelVersion } from "./api";
import { VersionPipelineSwitch } from "./VersionPipelineSwitch";
import { pipelinesRunningModel, pipelinesToSwitch } from "./versionPipelines";
import type { ModelPipelineStep } from "./videoModelApi";

const version = { id: "v5", version: 5 } as ModelVersion;

function step(definition: string, name: string, versionNumber: number): ModelPipelineStep {
  return {
    definition_id: definition,
    definition_name: name,
    node_key: "predict",
    display_name: "Predict",
    model_version_id: `v${versionNumber}`,
    version: versionNumber,
  };
}

describe("VersionPipelineSwitch", () => {
  const rows = pipelinesRunningModel([
    step("d2", "Game video to possessions (women's)", 4),
    step("d1", "Game video to possessions", 4),
    step("d3", "Nightly rescore", 5),
  ]);

  it("groups steps by pipeline and preselects only pipelines on another version", () => {
    expect(rows.map((row) => row.name)).toEqual([
      "Game video to possessions",
      "Game video to possessions (women's)",
      "Nightly rescore",
    ]);
    expect(pipelinesToSwitch(rows, version)).toEqual(["d1", "d2"]);
  });

  it("shows each pipeline's current version and marks one already on this version", () => {
    const markup = renderToStaticMarkup(
      <VersionPipelineSwitch
        version={version}
        rows={rows}
        loading={false}
        failed={null}
        selected={["d1", "d2"]}
        onSelectedChange={vi.fn()}
      />,
    );
    expect(markup).toContain("Run version 5 in these pipelines");
    expect(markup.match(/Runs version 4 now/g)).toHaveLength(2);
    expect(markup).toContain("Already runs this version");
  });

  it("explains when no pipeline predicts with the model", () => {
    const markup = renderToStaticMarkup(
      <VersionPipelineSwitch
        version={version}
        rows={[]}
        loading={false}
        failed={null}
        selected={[]}
        onSelectedChange={vi.fn()}
      />,
    );
    expect(markup).toContain("No pipeline predicts with this model yet.");
  });
});
