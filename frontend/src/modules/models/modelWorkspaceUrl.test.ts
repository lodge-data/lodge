import { describe, expect, it } from "vitest";

import { modelWorkspaceUrl } from "./modelWorkspaceUrl";

describe("modelWorkspaceUrl", () => {
  it("targets the project-wide Model Workspace singleton", () => {
    expect(modelWorkspaceUrl("project-1")).toBe(
      "/projects/project-1/research?workspace_kind=model_studio&workspace_id=project-1",
    );
  });

  it("carries model selection and creation intent into the workspace", () => {
    expect(modelWorkspaceUrl("project-1", { modelId: "model-2" })).toContain(
      "model=model-2",
    );
    expect(modelWorkspaceUrl("project-1", { creating: true })).toContain(
      "new=1",
    );
  });

  it("carries the studio tab so a link can open a model on it", () => {
    expect(modelWorkspaceUrl("project-1", { tab: "deploy" })).toContain(
      "tab=deploy",
    );
  });
});
