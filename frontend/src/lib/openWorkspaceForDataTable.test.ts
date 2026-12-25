// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";

import { setViewAs } from "@/api/viewAs";
import { viewAsSomeone } from "@/api/viewAsTestSession";
import { openWorkspaceForDataTable } from "./openWorkspaceForDataTable";

const row = (id: string, dataSourceId: string | null) => ({
  id,
  data_source_kind: "datatable",
  data_source_id: dataSourceId,
  archived_at: null,
});

function open(rows: ReturnType<typeof row>[]) {
  const create = vi.fn(async () => row("minted", "table"));
  const opened = openWorkspaceForDataTable({
    projectId: "p",
    datatableId: "table",
    datatableName: "Players",
    list: async () => rows,
    create,
    standaloneRoute: (projectId, workspaceId) => `/${projectId}/${workspaceId}`,
  });
  return { opened, create };
}

afterEach(() => setViewAs(null));

describe("openWorkspaceForDataTable", () => {
  it("mints a bound workspace when none exists", async () => {
    const { opened, create } = open([row("other", "elsewhere")]);
    await expect(opened).resolves.toBe("/p/minted");
    expect(create).toHaveBeenCalledOnce();
  });

  it("opens the bound workspace while viewing as someone", async () => {
    viewAsSomeone();
    const { opened, create } = open([row("bound", "table")]);
    await expect(opened).resolves.toBe("/p/bound");
    expect(create).not.toHaveBeenCalled();
  });

  it("mints nothing while viewing as someone", async () => {
    viewAsSomeone();
    const { opened, create } = open([]);
    await expect(opened).resolves.toBeNull();
    expect(create).not.toHaveBeenCalled();
  });
});
