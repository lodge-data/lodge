// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type { MovePreview } from "@/modules/library/api";

const library = vi.hoisted(() => ({
  resolveLibraryFolder: vi.fn(),
  move: vi.fn(),
}));
const dialog = vi.hoisted(() => ({ answers: [] as unknown[] }));

vi.mock("@/modules/library/api", async (original) => {
  const actual = await original<typeof import("@/modules/library/api")>();
  return {
    ...actual,
    resolveLibraryFolder: library.resolveLibraryFolder,
    libraryApi: { ...actual.libraryApi, move: library.move },
  };
});
vi.mock("@/providers/ConfirmProvider", () => ({ useConfirm: () => vi.fn() }));
vi.mock("@/modules/library/LibraryMyFilesMoveDialog", () => ({
  LibraryMyFilesMoveDialog: ({
    preview,
    onAnswer,
  }: {
    preview: MovePreview;
    onAnswer: (choice: { keepSharing: boolean }) => void;
  }) => {
    dialog.answers.push(preview);
    queueMicrotask(() => onAnswer({ keepSharing: false }));
    return <div data-testid="my-files-dialog" />;
  },
}));

import { ConfirmAccessChange } from "@/modules/library/api";
import { AppPrivateDependencies } from "./AppPrivateDependencies";

const preview: MovePreview = {
  confirmation_token: "token-1",
  item_count: 1,
  access_changed_count: 1,
  message: null,
  leaving_my_files_count: 1,
  entering_my_files_count: 0,
  destination_name: "Project",
};

let container: HTMLDivElement;
let root: Root;

beforeEach(() => {
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  vi.clearAllMocks();
  dialog.answers = [];
  library.resolveLibraryFolder.mockResolvedValue("root-1");
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
});

afterEach(() => {
  act(() => root.unmount());
  container.remove();
});

function mount(onMoved = vi.fn()) {
  act(() =>
    root.render(
      <AppPrivateDependencies
        projectId="project-1"
        dependencies={[
          {
            asset_kind: "datatable",
            asset_id: "table-1",
            name: "Possession source timing issues",
          },
        ]}
        onMoved={onMoved}
      />,
    ),
  );
  return onMoved;
}

async function clickMove() {
  const button = [...container.querySelectorAll("button")].find((node) =>
    node.textContent?.includes("Move to project library"),
  );
  expect(button).toBeDefined();
  await act(async () => {
    button!.click();
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
}

it("names the private asset and what everyone else sees", () => {
  mount();
  expect(container.textContent).toContain(
    "“Possession source timing issues” is in your My files, so only you can open it.",
  );
  expect(container.textContent).toContain("gets a not-found error");
});

it("moves the asset to the project root after the My files confirmation", async () => {
  library.move
    .mockRejectedValueOnce(new ConfirmAccessChange(preview))
    .mockResolvedValueOnce({ moved: [] });
  const onMoved = mount();

  await clickMove();

  expect(library.resolveLibraryFolder).toHaveBeenCalledWith("project-1", "root");
  expect(dialog.answers).toEqual([preview]);
  expect(library.move).toHaveBeenLastCalledWith(
    "project-1",
    [{ type: "datatable", id: "table-1" }],
    "root-1",
    "token-1",
    false,
  );
  expect(onMoved).toHaveBeenCalledTimes(1);
});

it("shows a refused move instead of reporting success", async () => {
  library.move.mockRejectedValueOnce(new Error("You cannot move this item"));
  const onMoved = mount();

  await clickMove();

  expect(container.textContent).toContain("You cannot move this item");
  expect(onMoved).not.toHaveBeenCalled();
});
