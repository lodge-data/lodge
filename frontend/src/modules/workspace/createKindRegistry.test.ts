import { describe, expect, it, vi } from "vitest";

const apiFetch = vi.hoisted(() => vi.fn());
vi.mock("@/api/client", () => ({ apiFetch }));

import { CREATE_REGISTRY, getPickerSpecs } from "./createKindRegistry";
import { PROJECT_WORKSPACE_CREATE_SPECS } from "./projectWorkspaceCreateActions";

describe("create kind registry", () => {
  it("offers video workspaces in the chat-pane picker", () => {
    const video = getPickerSpecs().find((spec) => spec.id === "video");
    expect(video).toBeDefined();
    expect(video?.picker?.workspaceType).toBe("video");
    expect(video?.picker?.openData("ws-1")).toEqual({ workspace_id: "ws-1" });
  });

  it("creates a video workspace by picking its source video", () => {
    const video = CREATE_REGISTRY.find((spec) => spec.id === "video");
    // Video workspaces are source-bound, so the create path has to be
    // the Video picker rather than a blank POST.
    expect(video?.action).toEqual({
      mode: "pick-source",
      targetKind: "video",
    });
  });

  it("backs every create-menu entry with a registry icon", () => {
    // The create menu resolves icons out of CREATE_REGISTRY by the
    // entry's icon kind or id, so a menu entry with no registry twin
    // (other than upload) would render a fallback mark.
    for (const spec of PROJECT_WORKSPACE_CREATE_SPECS) {
      if (spec.id === "upload") continue;
      const iconId = spec.iconKind ?? spec.id;
      expect(CREATE_REGISTRY.some((entry) => entry.id === iconId)).toBe(true);
    }
  });

  it("lists every project pipeline in the picker, including ones created by the API", async () => {
    apiFetch.mockResolvedValueOnce([
      { id: "p-1", name: "Untitled pipeline" },
      { id: "p-2", name: "Game video to possessions" },
    ]);
    const pipelines = getPickerSpecs().find((spec) => spec.id === "workflow_automation");
    const rows = await pipelines!.picker!.list("project-1", new AbortController().signal);
    expect(apiFetch).toHaveBeenCalledWith(
      "/admin/pipelines/definitions?project_id=project-1",
      expect.anything(),
    );
    expect(rows.map((row) => row.label)).toEqual([
      "Untitled pipeline",
      "Game video to possessions",
    ]);
  });

  it("asks for a name before creating a transform", () => {
    const transform = PROJECT_WORKSPACE_CREATE_SPECS.find((spec) => spec.id === "transform");
    expect(transform?.action.mode).toBe("create-and-navigate");
    if (transform?.action.mode !== "create-and-navigate") return;
    expect(transform.action.createBody("project-1", "Plays by game")).toEqual({
      project_id: "project-1",
      display_name: "Plays by game",
      kind: "sql",
    });
  });
});
