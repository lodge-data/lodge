// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { ManagedPipelineDefinition } from "@/modules/pipelines/api";

import { WorkflowOutputFolder } from "./WorkflowOutputFolder";

const mocks = vi.hoisted(() => {
  const folder = (id: string, names: string[]) => ({
    id,
    name: names[names.length - 1],
    parent_id: null,
    is_root: id === "root-id",
    restricted: false,
    starred: false,
    kind: "folder",
    in_my_files: false,
    path: {
      segments: names.map((name, index) => ({
        id: index === names.length - 1 ? id : `parent-${index}`,
        name,
        kind: "folder",
      })),
    },
  });
  return {
    folders: {
      root: folder("root-id", ["Shared files"]),
      "reports-id": folder("reports-id", ["Shared files", "Reports"]),
    } as Record<string, ReturnType<typeof folder>>,
    destination: vi.fn(),
    update: vi.fn(),
  };
});

vi.mock("@/modules/library/api", () => ({
  libraryApi: {
    folder: vi.fn(async (_project: string, id: string) => mocks.folders[id]),
  },
}));
vi.mock("@/modules/pipelines/pipelineOutputFolderApi", () => ({
  getPipelineOutputDestination: mocks.destination,
}));
vi.mock("@/modules/pipelines/api", () => ({
  updateManagedPipelineDefinition: mocks.update,
}));

const definition = {
  id: "def-1",
  project_id: "p1",
  output_folder_id: "reports-id",
} as ManagedPipelineDefinition;

let host: HTMLDivElement;
let root: Root;

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
});

afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
  vi.clearAllMocks();
});

function button(name: string): HTMLButtonElement {
  const found = Array.from(document.querySelectorAll("button")).find(
    (element) =>
      element.textContent?.trim() === name ||
      element.getAttribute("aria-label") === name,
  );
  if (!found) throw new Error(`No button ${name}`);
  return found;
}

async function open(onUpdated = vi.fn()) {
  await act(async () =>
    root.render(
      <WorkflowOutputFolder
        definition={definition}
        onDefinitionUpdated={onUpdated}
      />,
    ),
  );
  await act(async () => button("Where outputs land").click());
}

function path(): string | undefined {
  return (
    document.querySelector('[data-testid="create-destination-path"]')
      ?.textContent ?? undefined
  );
}

describe("WorkflowOutputFolder", () => {
  it("shows the pipeline's own folder as the default destination", async () => {
    mocks.destination.mockResolvedValue({
      output_folder_id: null,
      folder_id: null,
      follows_pipeline: true,
      chosen_unavailable: false,
    });
    await open();
    expect(path()).toBe("Shared files");
    expect(document.body.textContent).toContain(
      "This is the pipeline's own folder.",
    );
    expect(() => button("Use the pipeline's folder")).toThrow();
  });

  it("shows a chosen folder and can return outputs to the pipeline's folder", async () => {
    mocks.destination.mockResolvedValue({
      output_folder_id: "reports-id",
      folder_id: "reports-id",
      follows_pipeline: false,
      chosen_unavailable: false,
    });
    const updated = { ...definition, output_folder_id: null };
    mocks.update.mockResolvedValue(updated);
    const onUpdated = vi.fn();
    await open(onUpdated);
    expect(path()).toBe("Shared files / Reports");
    await act(async () => button("Use the pipeline's folder").click());
    expect(mocks.update).toHaveBeenCalledWith("def-1", {
      output_folder_id: null,
    });
    expect(onUpdated).toHaveBeenCalledWith(updated);
  });

  it("warns when the chosen folder can no longer receive outputs", async () => {
    mocks.destination.mockResolvedValue({
      output_folder_id: "reports-id",
      folder_id: null,
      follows_pipeline: true,
      chosen_unavailable: true,
    });
    await open();
    expect(path()).toBe("Shared files");
    expect(document.querySelector('[role="status"]')?.textContent).toContain(
      "The chosen folder is in the trash or private",
    );
  });
});
