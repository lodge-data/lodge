// @vitest-environment jsdom
import { act, useState } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type {
  ManagedPipelineDefinition,
  ManagedPipelineNodeRead,
} from "../api";
import type { StepOutputDestination } from "../pipelineOutputFolderApi";

import { StepOutputFolderSection } from "./StepOutputFolderSection";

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
      "asana-id": folder("asana-id", ["Shared files", "Asana"]),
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
vi.mock("@/modules/pipelines/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/modules/pipelines/api")>()),
  updateManagedPipelineDefinition: mocks.update,
}));
// The real picker browses the Library tree; this one chooses Asana directly
// and shows a rejection the way the real picker does.
vi.mock("@/modules/library/LibraryFolderPicker", () => ({
  LibraryFolderPicker: ({
    onChoose,
    onClose,
  }: {
    onChoose: (folder: unknown) => Promise<void>;
    onClose: () => void;
  }) => {
    const [error, setError] = useState("");
    return (
      <div>
        <button
          type="button"
          onClick={() =>
            void onChoose(mocks.folders["asana-id"]).then(onClose, (cause) =>
              setError(String((cause as Error).message)),
            )
          }
        >
          Choose Asana
        </button>
        {error ? <p data-testid="picker-error">{error}</p> : null}
      </div>
    );
  },
}));

function stepNode(config: Record<string, unknown>): ManagedPipelineNodeRead {
  return {
    node_key: "sync_asana",
    node_type: "connector",
    display_name: "Sync Asana",
    config,
    dependencies: [],
    position: {},
    enabled: true,
  } as unknown as ManagedPipelineNodeRead;
}

function pipeline(node: ManagedPipelineNodeRead): ManagedPipelineDefinition {
  return {
    id: "def-1",
    project_id: "p1",
    output_folder_id: "reports-id",
    nodes: [node],
  } as unknown as ManagedPipelineDefinition;
}

function stepDestination(
  overrides: Partial<StepOutputDestination>,
): StepOutputDestination {
  return {
    node_key: "sync_asana",
    output_folder_id: null,
    folder_id: "reports-id",
    folder_name: "Reports",
    inherited: true,
    chosen_unavailable: false,
    ...overrides,
  };
}

function respondWith(steps: StepOutputDestination[]) {
  mocks.destination.mockResolvedValue({
    output_folder_id: "reports-id",
    folder_id: "reports-id",
    follows_pipeline: false,
    chosen_unavailable: false,
    steps,
  });
}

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

async function render(
  node: ManagedPipelineNodeRead,
  onUpdated = vi.fn(),
) {
  await act(async () =>
    root.render(
      <StepOutputFolderSection
        definition={pipeline(node)}
        node={node}
        onDefinitionUpdated={onUpdated}
      />,
    ),
  );
}

function button(name: string): HTMLButtonElement {
  const found = Array.from(document.querySelectorAll("button")).find(
    (element) => element.textContent?.trim() === name,
  );
  if (!found) throw new Error(`No button ${name}`);
  return found;
}

function path(): string | undefined {
  return (
    document.querySelector('[data-testid="create-destination-path"]')
      ?.textContent ?? undefined
  );
}

describe("StepOutputFolderSection", () => {
  it("shows the pipeline's destination when the step names no folder", async () => {
    respondWith([stepDestination({})]);

    await render(stepNode({ connector_id: "c1" }));

    expect(path()).toBe("Shared files / Reports");
    expect(document.body.textContent).toContain("Same as the pipeline");
    expect(document.body.textContent).toContain("New outputs go here.");
    expect(() => button("Use the pipeline's folder")).toThrow();
  });

  it("renders nothing for a step that creates no outputs", async () => {
    respondWith([]);

    await render(stepNode({}));

    expect(
      document.querySelector('[data-testid="step-output-folder"]'),
    ).toBeNull();
  });

  it("says why the destination could not be loaded", async () => {
    mocks.destination.mockRejectedValue(new Error("Pipeline not found"));

    await render(stepNode({}));

    expect(document.querySelector('[role="alert"]')?.textContent).toContain(
      "Pipeline not found",
    );
  });

  it("saves a chosen folder on the step and keeps its other settings", async () => {
    respondWith([stepDestination({})]);
    const node = stepNode({ connector_id: "c1" });
    const updated = pipeline(
      stepNode({ connector_id: "c1", output_folder_id: "asana-id" }),
    );
    mocks.update.mockResolvedValue(updated);
    const onUpdated = vi.fn();
    await render(node, onUpdated);

    await act(async () => button("Change").click());
    await act(async () => button("Choose Asana").click());

    expect(mocks.update).toHaveBeenCalledWith("def-1", {
      nodes: [
        expect.objectContaining({
          node_key: "sync_asana",
          config: { connector_id: "c1", output_folder_id: "asana-id" },
        }),
      ],
    });
    expect(onUpdated).toHaveBeenCalledWith(updated);
  });

  it("keeps the picker open with the server's reason when a folder is refused", async () => {
    respondWith([stepDestination({})]);
    mocks.update.mockRejectedValue(
      new Error('Step "Sync Asana" cannot save to that folder: it is private'),
    );
    const onUpdated = vi.fn();
    await render(stepNode({ connector_id: "c1" }), onUpdated);

    await act(async () => button("Change").click());
    await act(async () => button("Choose Asana").click());

    expect(
      document.querySelector('[data-testid="picker-error"]')?.textContent,
    ).toContain('Step "Sync Asana" cannot save to that folder');
    expect(onUpdated).not.toHaveBeenCalled();
  });

  it("returns a step with its own folder to the pipeline's destination", async () => {
    respondWith([
      stepDestination({
        output_folder_id: "asana-id",
        folder_id: "asana-id",
        folder_name: "Asana",
        inherited: false,
      }),
    ]);
    mocks.update.mockResolvedValue(pipeline(stepNode({ connector_id: "c1" })));
    await render(stepNode({ connector_id: "c1", output_folder_id: "asana-id" }));
    expect(path()).toBe("Shared files / Asana");

    await act(async () => button("Use the pipeline's folder").click());

    expect(mocks.update).toHaveBeenCalledWith("def-1", {
      nodes: [expect.objectContaining({ config: { connector_id: "c1" } })],
    });
  });

  it("shows why a reset failed", async () => {
    respondWith([
      stepDestination({
        output_folder_id: "asana-id",
        folder_id: "asana-id",
        inherited: false,
      }),
    ]);
    mocks.update.mockRejectedValue(new Error("Pipeline is locked"));
    await render(stepNode({ output_folder_id: "asana-id" }));

    await act(async () => button("Use the pipeline's folder").click());

    expect(document.querySelector('[role="alert"]')?.textContent).toContain(
      "Pipeline is locked",
    );
  });

  it("warns when the step's folder can no longer receive outputs", async () => {
    respondWith([
      stepDestination({
        output_folder_id: "asana-id",
        folder_id: "reports-id",
        inherited: true,
        chosen_unavailable: true,
      }),
    ]);

    await render(stepNode({ output_folder_id: "asana-id" }));

    expect(path()).toBe("Shared files / Reports");
    expect(document.querySelector('[role="status"]')?.textContent).toContain(
      "The folder chosen for this step is in the trash or private",
    );
    expect(document.body.textContent).not.toContain("Same as the pipeline");
  });
});
