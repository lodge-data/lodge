// @vitest-environment jsdom
import { act, type ReactElement } from "react";
import { createRoot } from "react-dom/client";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { setViewAs } from "@/api/viewAs";
import { viewAsSomeone } from "@/api/viewAsTestSession";

const documents = vi.hoisted(() => ({
  openDocumentWorkspaceForSource: vi.fn(),
}));
vi.mock("@/modules/document-workspaces/api", () => documents);
const videos = vi.hoisted(() => ({ openVideoWorkspace: vi.fn() }));
vi.mock("@/modules/video/api", () => videos);
const spreadsheets = vi.hoisted(() => ({
  createSpreadsheetWorkspace: vi.fn(),
  listSpreadsheetWorkspaces: vi.fn(),
}));
vi.mock("@/modules/spreadsheet/api", () => spreadsheets);
const client = vi.hoisted(() => ({ apiFetch: vi.fn() }));
vi.mock("@/api/client", async (actual) => ({
  ...(await actual<typeof import("@/api/client")>()),
  apiFetch: client.apiFetch,
}));
import { DocumentOpenRedirectPage } from "./DocumentOpenRedirectPage";
import { VideoOpenRedirectPage } from "./VideoInfoPage";
import { DataTableOpenRedirectPage } from "./DataTablePickRedirectPage";
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });

function Landed() {
  const location = useLocation();
  return <output>{location.pathname + location.search}</output>;
}

async function land(path: string, pattern: string, page: ReactElement) {
  const host = document.createElement("div");
  const root = createRoot(host);
  await act(async () =>
    root.render(
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path={pattern} element={page} />
          <Route path="*" element={<Landed />} />
        </Routes>
      </MemoryRouter>,
    ),
  );
  await act(async () => {});
  const landed = host.querySelector("output")?.textContent ?? null;
  await act(async () => root.unmount());
  return landed;
}

beforeEach(() => {
  vi.clearAllMocks();
  viewAsSomeone();
});
afterEach(() => setViewAs(null));

it("shows a document's own page instead of opening its workspace", async () => {
  await expect(
    land(
      "/projects/p/documents/d/open?page=2",
      "/projects/:projectId/documents/:assetId/open",
      <DocumentOpenRedirectPage />,
    ),
  ).resolves.toBe("/projects/p/documents/d?page=2");
  expect(documents.openDocumentWorkspaceForSource).not.toHaveBeenCalled();
});

it("shows a video's own page instead of opening its workspace", async () => {
  await expect(
    land(
      "/projects/p/videos/v/open",
      "/projects/:projectId/videos/:assetId/open",
      <VideoOpenRedirectPage />,
    ),
  ).resolves.toBe("/projects/p/videos/v");
  expect(videos.openVideoWorkspace).not.toHaveBeenCalled();
});

it("shows a table's own page when it has no spreadsheet to open", async () => {
  client.apiFetch.mockResolvedValue({ id: "t", display_name: "Players" });
  spreadsheets.listSpreadsheetWorkspaces.mockResolvedValue([]);
  await expect(
    land(
      "/projects/p/tables/t/open",
      "/projects/:projectId/tables/:assetId/open",
      <DataTableOpenRedirectPage />,
    ),
  ).resolves.toBe("/projects/p/tables/t");
  expect(spreadsheets.createSpreadsheetWorkspace).not.toHaveBeenCalled();
});
