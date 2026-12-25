import { describe, expect, it } from "vitest";

import {
  activeWorkMatchesTab,
  activeWorkStatusLabel,
  type ActiveWorkEntry,
} from "./useProjectActiveWork";

const item: ActiveWorkEntry = {
  id: "managed_pipeline_run:run-1",
  kind: "managed_pipeline_run",
  label: "Nightly sync",
  status: "running",
  at: "2026-08-29T12:00:00Z",
  workspace_kind: "workflow_automation",
  workspace_id: "automation-1",
  resource_id: null,
};

describe("project active work", () => {
  it("matches an exact workspace without lighting up another workspace", () => {
    expect(activeWorkMatchesTab(item, "workflow_automation", "automation-1")).toBe(
      true,
    );
    expect(activeWorkMatchesTab(item, "workflow_automation", "automation-2")).toBe(
      false,
    );
    expect(activeWorkMatchesTab(item, "ontology", "ontology-1")).toBe(false);
  });

  it("matches project-scoped work to every tab of its workspace kind", () => {
    expect(
      activeWorkMatchesTab(
        { ...item, workspace_kind: "ontology", workspace_id: null },
        "ontology",
        "ontology-1",
      ),
    ).toBe(true);
  });

  it("uses concise operational status labels", () => {
    expect(activeWorkStatusLabel("awaiting_approval")).toBe("Needs approval");
    expect(activeWorkStatusLabel("provisioning")).toBe("Starting");
    expect(activeWorkStatusLabel("running")).toBe("Running");
  });
});
