// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { initialOntologyStudioDeepLink } from "@/modules/research-agent/workspaces/ontologyStudioDeepLink";
import { OntologyStudioHubPage } from "./WorkspaceHubPage";

vi.mock("@/modules/workspace-hub/api", () => ({
  fetchWorkspaceMeta: () => new Promise(() => undefined),
  listLinkedConversations: () => new Promise(() => undefined),
  listWorkspaceSnapshots: () => new Promise(() => undefined),
}));

function Opened() {
  const { pathname, search } = useLocation();
  return <output data-testid="opened">{`${pathname}${search}`}</output>;
}

let root: Root;
let container: HTMLDivElement;

function open(search: string) {
  act(() =>
    root.render(
      <MemoryRouter initialEntries={[`/projects/p1/ontology-studio/w1${search}`]}>
        <Routes>
          <Route
            path="/projects/:projectId/ontology-studio/:workspaceId"
            element={<OntologyStudioHubPage />}
          />
          <Route path="/projects/:projectId/research" element={<Opened />} />
        </Routes>
      </MemoryRouter>,
    ),
  );
}

const opened = () => container.querySelector('[data-testid="opened"]');

beforeEach(() => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  container = document.createElement("div");
  document.body.append(container);
  root = createRoot(container);
});

afterEach(() => {
  act(() => root.unmount());
  container.remove();
  vi.unstubAllGlobals();
});

describe("OntologyStudioHubPage", () => {
  it("opens the Data Map at the section a link names", () => {
    open("?section=curation&tab=revisions&workspace_id=other");
    const url = new URL(
      opened()?.textContent ?? "",
      "https://lodge.test",
    );
    expect(url.pathname).toBe("/projects/p1/research");
    expect(url.searchParams.getAll("workspace_id")).toEqual(["w1"]);
    expect(url.searchParams.get("workspace_kind")).toBe("ontology");
    expect(initialOntologyStudioDeepLink(url, "w1")).toEqual({
      section: "curation",
      payload: { tab: "revisions" },
    });
  });

  it("stays on the info page when no section is named", () => {
    open("");
    expect(opened()).toBeNull();
  });
});
