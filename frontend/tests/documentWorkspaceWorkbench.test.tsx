// @vitest-environment jsdom
import { act, useEffect } from "react";
import { createRoot, type Root } from "react-dom/client";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { DocumentWorkspace } from "../src/modules/research-agent/workspaces/DocumentWorkspace";
import { DocumentWorkspaceEditorPage } from "../src/modules/document-workspaces/DocumentWorkspaceEditorPage";
import { DocumentWorkspaceWorkbench } from "../src/modules/document-workspaces/DocumentWorkspaceWorkbench";

const state = vi.hoisted(() => ({
  canEdit: true,
  save: vi.fn().mockResolvedValue(undefined),
  materialize: vi.fn().mockResolvedValue({
    asset_kind: "document",
    asset_id: "document-1",
    target_mode: "create_asset",
  }),
  getWorkspace: vi.fn().mockResolvedValue({
    id: "workspace-1",
    project_id: "project-1",
    name: "Operations report",
  }),
}));
vi.mock("@/lib/i18n", async (importOriginal) => {
  const t = (value: string) => value;
  return {
    ...(await importOriginal<object>()),
    useI18n: () => ({ t }),
    defineSourceText: t,
  };
});
vi.mock("@/hooks/useProjectEntitlements", () => ({
  useProjectEntitlements: () => ({
    has: () => state.canEdit,
    loading: false,
    error: null,
  }),
}));
vi.mock("@/modules/document-workspaces/api", () => ({
  getDocumentWorkspace: (...args: unknown[]) => state.getWorkspace(...args),
}));
vi.mock("@/api/client", () => ({
  apiFetch: async (path: string) => {
    if (path === "/manifest/assets") return { assets: [] };
    if (path === "/manifest/workspaces")
      return {
        workspaces: [
          {
            workspace_kind: "document_workspace",
            mutating: true,
            materialization_targets: [
              {
                asset_kind: "document",
                modes: ["create_asset"],
                default_mode: "create_asset",
                label: "Document",
                registry_materializer: true,
              },
            ],
          },
        ],
      };
    throw new Error(`Unexpected request: ${path}`);
  },
}));
vi.mock("@/modules/workspace/materializationApi", async (importOriginal) => ({
  ...(await importOriginal<object>()),
  materializeWorkspaceTarget: (...args: unknown[]) =>
    state.materialize(...args),
}));
vi.mock("@/modules/library/createDestination", () => ({
  useCreateDestination: () => ({
    folder: { id: "folder-1", name: "Reports" },
    setFolder: vi.fn(),
    error: "",
  }),
}));
vi.mock("@/modules/library/CreateDestinationField", () => ({
  CreateDestinationField: () => null,
}));
vi.mock("@/modules/document-workspaces/CollaboraEditor", () => ({
  CollaboraEditor: ({
    viewOnly,
    saveRef,
  }: {
    viewOnly: boolean;
    saveRef: { current: unknown };
  }) => {
    useEffect(() => {
      saveRef.current = state.save;
      return () => {
        saveRef.current = null;
      };
    }, [saveRef]);
    return <div data-editor-mode={viewOnly ? "read" : "write"} />;
  },
}));
vi.mock("@/modules/lineage/CitationButton", () => ({
  CitationButton: () => <button>Cite</button>,
}));
vi.mock("@/modules/lineage/BundleExportButton", () => ({
  BundleExportButton: () => <button>Export</button>,
}));
vi.mock("@/modules/versions/VersionHistorySection", () => ({
  VersionHistorySection: () => <div>Document versions</div>,
}));
vi.mock("@/modules/document-workspaces/DocumentWorkspaceLocationPanel", () => ({
  DocumentWorkspaceLocationPanel: () => <div>Document locations</div>,
}));
vi.mock("react-router-dom", async (importOriginal) => ({
  ...(await importOriginal<object>()),
  useParams: () => ({ workspaceId: "workspace-1" }),
}));

let root: Root;
let container: HTMLDivElement;
beforeEach(() => {
  (globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true;
  state.canEdit = true;
  state.save.mockReset().mockResolvedValue(undefined);
  state.materialize.mockClear();
  container = document.createElement("div");
  document.body.append(container);
  root = createRoot(container);
});
afterEach(async () => {
  await act(async () => root.unmount());
  container.remove();
});
async function render(element: React.ReactNode) {
  await act(async () => root.render(<MemoryRouter>{element}</MemoryRouter>));
}
async function click(label: string) {
  const button = Array.from(document.querySelectorAll("button")).find(
    (node) =>
      node.getAttribute("aria-label") === label || node.textContent === label,
  );
  expect(button, label).toBeTruthy();
  await act(async () => button!.click());
}

describe("document workspace workbench", () => {
  it.each(["research", "standalone"])(
    "loads Materialize without a route-level manifest provider in %s",
    async (surface) => {
      await render(
        surface === "research" ? (
          <DocumentWorkspace initialData={{ workspace_id: "workspace-1" }} />
        ) : (
          <DocumentWorkspaceEditorPage />
        ),
      );
      expect(
        container.querySelector('[data-editor-mode="write"]'),
      ).not.toBeNull();
      expect(
        container.querySelector('[aria-label="Document workspace actions"]'),
      ).not.toBeNull();
      expect(
        container.querySelector('[aria-label="Materialize"]'),
      ).not.toBeNull();
      expect(container.textContent).toContain("Operations report");
      await click("Version history");
      expect(container.textContent).toContain("Document versions");
    },
  );
  it("keeps read-only project members in view mode without write actions", async () => {
    state.canEdit = false;
    await render(<DocumentWorkspaceWorkbench workspaceId="workspace-1" />);
    expect(container.querySelector('[data-editor-mode="read"]')).not.toBeNull();
    expect(container.querySelector('[aria-label="Materialize"]')).toBeNull();
    expect(container.querySelector('[aria-label="Save now"]')).toBeNull();
  });
  it("waits for the document save before materializing", async () => {
    let saved!: () => void;
    state.save.mockImplementationOnce(
      () =>
        new Promise<void>((resolve) => {
          saved = resolve;
        }),
    );
    await render(<DocumentWorkspaceWorkbench workspaceId="workspace-1" />);
    await click("Materialize");
    await act(async () => {
      const buttons = Array.from(document.querySelectorAll("button"));
      buttons
        .filter((node) => node.textContent === "Materialize")
        .at(-1)!
        .click();
    });
    expect(state.save).toHaveBeenCalledOnce();
    expect(state.materialize).not.toHaveBeenCalled();
    await act(async () => saved());
    expect(state.materialize).toHaveBeenCalledWith(
      expect.objectContaining({
        workspaceKind: "document_workspace",
        workspaceId: "workspace-1",
        targetMode: "create_asset",
        folderId: "folder-1",
      }),
    );
  });
  it("does not materialize when saving fails", async () => {
    state.save.mockRejectedValueOnce(new Error("Save failed"));
    await render(<DocumentWorkspaceWorkbench workspaceId="workspace-1" />);
    await click("Materialize");
    await act(async () => {
      const buttons = Array.from(document.querySelectorAll("button"));
      buttons
        .filter((node) => node.textContent === "Materialize")
        .at(-1)!
        .click();
    });
    expect(state.save).toHaveBeenCalledOnce();
    expect(state.materialize).not.toHaveBeenCalled();
  });
});
