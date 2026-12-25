import { beforeEach, describe, expect, it, vi } from "vitest";

const apiFetch = vi.hoisted(() => vi.fn());
vi.mock("@/api/client", () => ({ apiFetch }));

import {
  getAppTemplatePublication,
  installAppTemplate,
  listAppTemplates,
  publishAppTemplate,
  unpublishAppTemplate,
} from "./api";

beforeEach(() => apiFetch.mockReset());

describe("app templates API", () => {
  it("lists the templates installable into a project and unwraps them", async () => {
    const template = { id: "t1", name: "Pipeline CRM" };
    apiFetch.mockResolvedValueOnce({ templates: [template] });
    const signal = new AbortController().signal;
    await expect(listAppTemplates("p 1", signal)).resolves.toEqual([template]);
    expect(apiFetch).toHaveBeenCalledWith("/app-templates?project_id=p+1", {
      signal,
    });
  });

  it("reads the project's active template row", async () => {
    apiFetch.mockResolvedValueOnce({ id: "row" });
    await getAppTemplatePublication("p1");
    expect(apiFetch).toHaveBeenCalledWith("/projects/p1/app-template", {
      signal: undefined,
    });
  });

  it("publishes with name, description, visibility and category", async () => {
    apiFetch.mockResolvedValueOnce({ id: "row" });
    await publishAppTemplate("p1", {
      name: "Pipeline CRM",
      description: null,
      visibility: "organization",
      category: null,
    });
    expect(apiFetch).toHaveBeenCalledWith("/projects/p1/app-template", {
      method: "POST",
      body: JSON.stringify({
        name: "Pipeline CRM",
        description: null,
        visibility: "organization",
        category: null,
      }),
    });
  });

  it("unpublishes with DELETE", async () => {
    apiFetch.mockResolvedValueOnce(undefined);
    await unpublishAppTemplate("p1");
    expect(apiFetch).toHaveBeenCalledWith("/projects/p1/app-template", {
      method: "DELETE",
    });
  });

  it("installs with every socket's binding and returns the report", async () => {
    const report = {
      install_id: "i1",
      app_workspace_id: "a1",
      created: { operation_types: 3 },
      needs_fit: [],
      fit_prompt: "Fit it",
    };
    apiFetch.mockResolvedValueOnce(report);
    const request = {
      entity_types: {
        deal: { bind: "builder_candidate" },
        touch: { add: true as const },
        person: { skip: true as const },
      },
      relationship_types: { deal_touch: { add: true as const } },
    };
    await expect(installAppTemplate("p1", "t1", request)).resolves.toEqual(
      report,
    );
    expect(apiFetch).toHaveBeenCalledWith(
      "/projects/p1/app-templates/t1/install",
      { method: "POST", body: JSON.stringify(request), headers: undefined },
    );
  });

  it("names the Library folder being browsed so the app is placed there", async () => {
    apiFetch.mockResolvedValueOnce({});
    const request = { entity_types: {}, relationship_types: {} };
    await installAppTemplate("p1", "t1", request, "folder-1");
    expect(apiFetch).toHaveBeenCalledWith(
      "/projects/p1/app-templates/t1/install",
      {
        method: "POST",
        body: JSON.stringify(request),
        headers: { "X-Lodge-Library-Folder": "folder-1" },
      },
    );
  });
});
