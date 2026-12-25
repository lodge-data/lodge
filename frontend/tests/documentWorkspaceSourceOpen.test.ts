import { afterEach, describe, expect, it, vi } from "vitest";

import { openSpreadsheetWorkspaceForDocument } from "../src/lib/openSpreadsheetWorkspaceForDocument";
import { openDocumentWorkspaceForSource } from "../src/modules/document-workspaces/api";

const projectId = "00000000-0000-4000-8000-000000000001";
const sourceDocumentId = "00000000-0000-4000-8000-000000000002";

describe("openDocumentWorkspaceForSource", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("delegates source-open duplicate decisions to the audited backend endpoint", async () => {
    const workspace = documentWorkspace({ id: "active-workspace" });
    const fetchMock = mockFetch([{ status: 200, body: workspace }]);

    await expect(
      openDocumentWorkspaceForSource(projectId, sourceDocumentId),
    ).resolves.toEqual(workspace);

    expect(paths(fetchMock)).toEqual([
      `/api/projects/${projectId}/document-workspaces/open-source/${sourceDocumentId}`,
    ]);
    expect((fetchMock.mock.calls[0][1] as RequestInit).method).toBe("POST");
  });
});

describe("openSpreadsheetWorkspaceForDocument", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("reuses an active document-backed spreadsheet workspace", async () => {
    const workspace = spreadsheetWorkspace({ id: "existing-workbook" });
    const fetchMock = mockFetch([{ status: 200, body: [workspace] }]);

    await expect(
      openSpreadsheetWorkspaceForDocument({
        projectId,
        documentId: sourceDocumentId,
        documentTitle: "Budget.xlsx",
      }),
    ).resolves.toBe(
      `/projects/${projectId}/workspaces/spreadsheet/${workspace.id}/standalone`,
    );

    expect(paths(fetchMock)).toEqual([
      `/api/spreadsheet-workspaces?project_id=${projectId}&include_archived=false&source_document_id=${sourceDocumentId}`,
    ]);
  });

  it("creates a document-backed spreadsheet workspace when none exists", async () => {
    const workspace = spreadsheetWorkspace({ id: "new-workbook" });
    const fetchMock = mockFetch([
      { status: 200, body: [] },
      { status: 201, body: workspace },
    ]);

    await expect(
      openSpreadsheetWorkspaceForDocument({
        projectId,
        documentId: sourceDocumentId,
        documentTitle: "Budget.xlsx",
      }),
    ).resolves.toBe(
      `/projects/${projectId}/workspaces/spreadsheet/${workspace.id}/standalone`,
    );

    expect(paths(fetchMock)).toEqual([
      `/api/spreadsheet-workspaces?project_id=${projectId}&include_archived=false&source_document_id=${sourceDocumentId}`,
      "/api/spreadsheet-workspaces",
    ]);
    expect(JSON.parse(String(fetchMock.mock.calls[1][1]?.body))).toEqual({
      project_id: projectId,
      name: "Budget.xlsx",
      data_source_kind: "document",
      source_document_id: sourceDocumentId,
    });
  });
});

function documentWorkspace(
  overrides: Partial<{
    id: string;
    archived_at: string | null;
  }> = {},
) {
  return {
    id: overrides.id ?? "workspace",
    project_id: projectId,
    name: "Interview transcript",
    description: null,
    source_document_id: sourceDocumentId,
    source_document_version_id: null,
    content_format: "blocknote_json",
    materialized_text: "",
    materialized_json: {},
    settings_json: {},
    created_by: null,
    created_at: "2026-04-29T09:00:00Z",
    updated_at: "2026-04-29T09:00:00Z",
    archived_at: overrides.archived_at ?? null,
  };
}

function spreadsheetWorkspace(
  overrides: Partial<{
    id: string;
    archived_at: string | null;
  }> = {},
) {
  return {
    id: overrides.id ?? "spreadsheet-workspace",
    project_id: projectId,
    name: "Budget.xlsx",
    description: null,
    data_source_kind: "document",
    data_source_id: null,
    source_document_id: sourceDocumentId,
    state_json: {},
    created_at: "2026-04-29T09:00:00Z",
    updated_at: "2026-04-29T09:00:00Z",
    archived_at: overrides.archived_at ?? null,
  };
}

function mockFetch(
  responses: Array<{
    status: number;
    body?: unknown;
  }>,
) {
  const fetchMock = vi.fn(async () => {
    const next = responses.shift();
    if (!next) throw new Error("Unexpected fetch call");
    return {
      ok: next.status >= 200 && next.status < 300,
      status: next.status,
      statusText: "OK",
      json: async () => next.body,
    } as Response;
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

function paths(fetchMock: ReturnType<typeof mockFetch>) {
  return fetchMock.mock.calls.map(([url]) => String(url));
}
