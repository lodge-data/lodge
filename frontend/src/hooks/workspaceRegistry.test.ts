import { describe, expect, it } from "vitest";

import { getWorkspaceOpenPath, getWorkspaceTabLabels } from "./workspaceRegistry";

describe("getWorkspaceOpenPath", () => {
  it("opens apps as a project tab", () => {
    expect(getWorkspaceOpenPath("app", "project", "app")).toBe(
      "/projects/project/research?workspace_kind=app&workspace_id=app",
    );
  });

  it("retains the research workspace for other kinds", () => {
    expect(getWorkspaceOpenPath("video", "project", "video")).toBe(
      "/projects/project/research?workspace_kind=video&workspace_id=video",
    );
  });
});

describe("getWorkspaceTabLabels", () => {
  it("shows the workspace name and keeps the kind in the title", () => {
    expect(getWorkspaceTabLabels("Network Analysis", "Supplier graph")).toEqual({
      label: "Supplier graph",
      title: "Supplier graph (Network Analysis)",
    });
  });

  it("falls back to the kind label when the workspace has no name", () => {
    expect(getWorkspaceTabLabels("Spreadsheet", null)).toEqual({
      label: "Spreadsheet",
      title: "Spreadsheet",
    });
  });

  it("treats a whitespace-only name as no name", () => {
    expect(getWorkspaceTabLabels("Ontology Studio", "   ").label).toBe(
      "Ontology Studio",
    );
  });

  it("trims a padded name rather than rendering the padding", () => {
    expect(getWorkspaceTabLabels("Transform", "  Revenue  ").label).toBe("Revenue");
  });
});
