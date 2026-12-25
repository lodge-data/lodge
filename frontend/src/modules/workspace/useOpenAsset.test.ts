import { describe, expect, it } from "vitest";
import { assetInfoPath, assetOpenPath, hasSeparateInfo } from "./useOpenAsset";

describe("opening an asset", () => {
  it("opens a data table in its spreadsheet, not its info page", () => {
    expect(assetOpenPath("datatable", "p", "t")).toBe(
      "/projects/p/tables/t/open",
    );
    expect(assetInfoPath("datatable", "p", "t")).toBe("/projects/p/tables/t");
  });

  it("opens documents and videos in their workspaces", () => {
    expect(assetOpenPath("document", "p", "d")).toBe(
      "/projects/p/documents/d/open",
    );
    expect(assetOpenPath("video", "p", "v")).toBe("/projects/p/videos/v/open");
  });

  it("opens workspace kinds in their tabbed workspace surface", () => {
    const path = assetOpenPath("spreadsheet_workspace", "p", "s");
    expect(path).toContain("/projects/p/research?");
    expect(path).toContain("workspace_id=s");
  });

  it("falls back to the info page only for kinds with nothing else to show", () => {
    expect(assetOpenPath("entity", "p", "e")).toBe("/projects/p/entities/e");
    expect(hasSeparateInfo("entity")).toBe(false);
    expect(hasSeparateInfo("datatable")).toBe(true);
    expect(hasSeparateInfo("spreadsheet_workspace")).toBe(true);
  });
});
