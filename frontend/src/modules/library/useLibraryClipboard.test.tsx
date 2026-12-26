// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useLibraryActions } from "./useLibraryActions";
import { useLibraryCommands } from "./useLibraryCommands";
import {
  ConfirmAccessChange,
  libraryApi,
  type LibraryItem,
  type MovePreview,
  type MoveResult,
  type TransferJob,
} from "./api";
import { LibraryMoveProgress } from "./LibraryMoveProgress";
import { toast } from "sonner";
import { writeLibraryClipboard } from "./libraryClipboard";
import { publishAuthBoundary } from "@/lib/authBoundary";

vi.mock("@/lib/i18n", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/i18n")>()),
  useI18n: () => ({
    t: (text: string, values?: { count: number }) =>
      text.replace("{count}", String(values?.count)),
  }),
}));
vi.mock("@/providers/ConfirmProvider", () => ({
  useConfirm: () => async () => true,
}));
vi.mock("sonner", () => ({
  toast: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() }),
}));

const item = {
  type: "document",
  id: "report",
  folder_id: "source",
  name: "Report",
  transfers: ["copy"],
} as LibraryItem;
let commands: ReturnType<typeof useLibraryCommands>;
let actions: ReturnType<typeof useLibraryActions>;
let root: Root;
let container: HTMLDivElement;
const transfer = vi.fn();
function Proof({ folder = "source", project = "project" }) {
  actions = useLibraryActions({
    projectId: project,
    folderId: folder,
    refresh: vi.fn(),
    clear: vi.fn(),
  });
  commands = useLibraryCommands({
    projectId: project,
    folderId: folder,
    selected: [item],
    canWrite: true,
    trash: false,
    actions,
    open: vi.fn(),
    link: () => "report",
    showDetails: vi.fn(),
    openInfo: vi.fn(),
    setTransfer: transfer,
  });
  return (
    <>
      <output>{commands.canPaste ? "Ready" : "Empty"}</output>
      <LibraryMoveProgress count={actions.movingCount} />
    </>
  );
}
beforeEach(async () => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  writeLibraryClipboard(null);
  transfer.mockClear();
  vi.clearAllMocks();
  container = document.createElement("div");
  root = createRoot(container);
  vi.spyOn(libraryApi, "startTransfer").mockResolvedValue({
    id: "transfer",
  } as TransferJob);
  await act(async () => root.render(<Proof />));
});
afterEach(async () => {
  await act(async () => root.unmount());
  vi.restoreAllMocks();
});

describe("Library clipboard", () => {
  it("copies into the current folder after the Library remounts", async () => {
    await act(async () => commands.command("copy-items"));
    await act(async () =>
      root.render(<Proof key="returned" folder="destination" />),
    );
    expect(commands.canPaste).toBe(true);
    await act(async () => commands.paste());
    expect(libraryApi.startTransfer).toHaveBeenCalledWith(
      "project",
      "copy",
      [{ type: "document", id: "report" }],
      "destination",
    );
    expect(commands.canPaste).toBe(true);
  });
  it("keeps a no-op cut in the clipboard without sending a move or notifying success", async () => {
    const move = vi.spyOn(libraryApi, "move");
    await act(async () => commands.copy(true));
    await act(async () => commands.paste());
    expect(move).not.toHaveBeenCalled();
    expect(commands.canPaste).toBe(true);
    expect(actions.message).toBe("Ready to move");
    expect(container.querySelector('[role="status"]')).toBeNull();
  });
  it("shows progress through a pending paste, prevents duplicate moves, and retains Undo", async () => {
    let finish!: (result: MoveResult) => void;
    const move = vi.spyOn(libraryApi, "move").mockImplementation(
      () =>
        new Promise((resolve) => {
          finish = resolve;
        }),
    );
    await act(async () => commands.copy(true));
    await act(async () => root.render(<Proof folder="destination" />));
    await act(async () => commands.paste());
    expect(container.querySelector('[role="status"]')?.textContent).toBe(
      "Moving 1 item…",
    );
    expect(actions.busy).toBe(true);
    expect(commands.canPaste).toBe(true);
    await act(async () => commands.paste());
    expect(move).toHaveBeenCalledTimes(1);
    await act(async () =>
      finish({
        moved: [{ ...item, from_folder_id: "source" }],
        preview: {} as MovePreview,
      }),
    );
    expect(container.querySelector('[role="status"]')).toBeNull();
    expect(commands.canPaste).toBe(false);
    expect(actions.busy).toBe(false);
    expect(toast.success).toHaveBeenCalledWith(
      "Items moved",
      expect.objectContaining({
        action: expect.objectContaining({ label: "Undo" }),
      }),
    );

    let undoDone!: () => void;
    vi.spyOn(libraryApi, "undoMove").mockImplementation(
      () =>
        new Promise((resolve) => {
          undoDone = resolve;
        }),
    );
    let undo!: Promise<void>;
    await act(async () => {
      undo = actions.undo();
    });
    expect(container.querySelector('[role="status"]')?.textContent).toBe(
      "Moving 1 item…",
    );
    await act(async () => {
      undoDone();
      await undo;
    });
    expect(container.querySelector('[role="status"]')).toBeNull();
    expect(actions.message).toBe("Undone");
  });
  it("says so when the item is already in the chosen folder", async () => {
    const move = vi.spyOn(libraryApi, "move");
    await act(async () => {
      await actions.move([item], "source", true);
    });
    expect(move).not.toHaveBeenCalled();
    expect(actions.message).toBe("This item is already in that folder");
    expect(toast).toHaveBeenCalledWith("This item is already in that folder");
  });
  it("clears progress on failure, reports the error, and keeps the cut available for retry", async () => {
    let fail!: (error: Error) => void;
    vi.spyOn(libraryApi, "move").mockImplementation(
      () =>
        new Promise((_resolve, reject) => {
          fail = reject;
        }),
    );
    await act(async () => commands.copy(true));
    await act(async () => root.render(<Proof folder="destination" />));
    await act(async () => commands.paste());
    expect(actions.movingCount).toBe(1);
    await act(async () => fail(new Error("Move failed")));
    expect(container.querySelector('[role="status"]')).toBeNull();
    expect(commands.canPaste).toBe(true);
    expect(actions.busy).toBe(false);
    expect(toast.error).toHaveBeenCalledWith("Error: Move failed");
    expect(toast.success).not.toHaveBeenCalled();
  });
  it("keeps access confirmation and clears progress when the person cancels", async () => {
    const move = vi
      .spyOn(libraryApi, "move")
      .mockRejectedValue(
        new ConfirmAccessChange({ entering_my_files_count: 1 } as MovePreview),
      );
    await act(async () => commands.copy(true));
    await act(async () => root.render(<Proof folder="destination" />));
    await act(async () => commands.paste());
    expect(actions.crossing).not.toBeNull();
    expect(actions.movingCount).toBe(1);
    await act(async () => actions.crossing?.answer(null));
    expect(container.querySelector('[role="status"]')).toBeNull();
    expect(move).toHaveBeenCalledTimes(1);
    expect(commands.canPaste).toBe(true);
    expect(toast.success).not.toHaveBeenCalled();
  });
  it("counts only items changing folders in a mixed selection", async () => {
    let finish!: (result: MoveResult) => void;
    vi.spyOn(libraryApi, "move").mockImplementation(
      () =>
        new Promise((resolve) => {
          finish = resolve;
        }),
    );
    let pending!: Promise<boolean>;
    await act(async () => {
      pending = actions.move(
        [
          item,
          { ...item, id: "second" },
          { ...item, id: "already-there", folder_id: "destination" },
        ],
        "destination",
      );
    });
    expect(container.querySelector('[role="status"]')?.textContent).toBe(
      "Moving 2 items…",
    );
    await act(async () => {
      finish({ moved: [], preview: {} as MovePreview });
      await pending;
    });
    expect(container.querySelector('[role="status"]')).toBeNull();
  });
  it("confines paste to the source project and clears copied items on logout", async () => {
    await act(async () => commands.copy(false));
    await act(async () => root.render(<Proof project="other-project" />));
    expect(commands.canPaste).toBe(false);
    await act(async () => commands.paste());
    expect(libraryApi.startTransfer).not.toHaveBeenCalled();
    await act(async () => {
      publishAuthBoundary(true);
      publishAuthBoundary(false);
    });
    await act(async () => root.render(<Proof />));
    expect(commands.canPaste).toBe(false);
  });
});
