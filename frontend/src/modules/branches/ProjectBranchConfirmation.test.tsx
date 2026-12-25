import type { ReactElement } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { BranchReviewFooter } from "./BranchReviewFooter";
import { ProjectBranchChanges } from "./ProjectBranchChanges";
import type { ProjectBranch } from "./api";

const controls = vi.hoisted(() => ({
  confirm: vi.fn(),
  start: vi.fn(),
  cleanup: () => {},
  busy: false,
  canManage: true,
}));
// Capture the actual component's action handlers without a DOM. Real browser
// verification separately covers provider rendering and React lifecycle timing.
vi.mock("react", async (importOriginal) => ({
  ...(await importOriginal<typeof import("react")>()),
  useState: (initial: unknown) => [initial, vi.fn()],
  useMemo: (factory: () => unknown) => factory(),
  useRef: (initial: unknown) => ({ current: initial }),
  useLayoutEffect: (effect: () => () => void) => {
    controls.cleanup = effect();
  },
}));
vi.mock("@/lib/i18n", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/i18n")>()),
  useI18n: () => ({ t: (text: string) => text }),
}));
vi.mock("@/providers/ConfirmProvider", () => ({
  useConfirm: () => controls.confirm,
}));
vi.mock("./ProjectBranchContext", () => ({
  useProjectBranch: () => ({ canManage: controls.canManage }),
}));
vi.mock("./useBranchReview", () => ({
  useBranchReview: () => ({
    review: {
      changes: [],
      checks: [],
      commit_id: "commit",
      has_staged: true,
    },
    busy: controls.busy,
    loading: false,
    start: controls.start,
  }),
}));

vi.mock("./useResolutionRebase", () => ({
  REBASE_ACTIVE: new Set(["queued", "running", "cancelling"]),
  useResolutionRebase: () => ({
    rebase: undefined,
    error: undefined,
    busy: false,
    start: vi.fn(),
  }),
}));

function action(label: string) {
  const tree = ProjectBranchChanges({
    environment: { id: "branch", status: "active" } as ProjectBranch,
    onEnvironmentChanged: async () => {},
  });
  function find(node: unknown): (() => Promise<void>) | undefined {
    if (Array.isArray(node)) {
      for (const child of node) {
        const result = find(child);
        if (result) return result;
      }
    } else if (node && typeof node === "object" && "props" in node) {
      const element = node as ReactElement<{
        children?: unknown;
        onClick?: () => Promise<void>;
      }>;
      if (element.type === BranchReviewFooter) {
        return find(BranchReviewFooter(element.props as Parameters<typeof BranchReviewFooter>[0]));
      }
      const { props } = element;
      // Buttons lead with an icon, so their text is the string children.
      const text = Array.isArray(props.children)
        ? props.children.filter((child) => typeof child === "string").join("")
        : props.children;
      if (text === label && props.onClick) return props.onClick;
      return find(props.children);
    }
  }
  const handler = find(tree);
  if (!handler) throw new Error(`Missing action: ${label}`);
  return handler;
}

beforeEach(() => {
  vi.clearAllMocks();
  controls.busy = false;
  controls.canManage = true;
  controls.confirm.mockResolvedValue(true);
  controls.start.mockResolvedValue(undefined);
});

describe("branch action confirmation", () => {
  it("preserves explicit source-retaining merge approval", async () => {
    await action("Check & merge")();
    expect(controls.confirm).toHaveBeenCalledWith(
      expect.objectContaining({
        variant: "default",
        confirmLabel: "Check & merge",
        description: expect.stringContaining("The source branch is retained"),
      }),
    );
    expect(controls.start).toHaveBeenCalledExactlyOnceWith(
      "merge",
      undefined,
      undefined,
      expect.any(Function),
    );
  });
  it("asks again, naming the count, before leaving uncommitted changes out", async () => {
    await action("Check & merge")();
    const confirmLeaveOut = controls.start.mock.calls[0][3] as (
      count: number,
    ) => Promise<boolean>;
    controls.confirm.mockClear();

    const accepted = await confirmLeaveOut(33181);

    expect(accepted).toBe(true);
    expect(controls.confirm).toHaveBeenCalledExactlyOnceWith(
      expect.objectContaining({
        variant: "destructive",
        confirmLabel: "Merge commit only",
        description: expect.stringContaining(
          "are not committed and will not be merged",
        ),
      }),
    );
  });
  it("keeps recoverable deletion explicitly confirmed", async () => {
    await action("Delete")();
    expect(controls.confirm).toHaveBeenCalledWith(
      expect.objectContaining({
        variant: "destructive",
        description: expect.stringContaining("preserved and can be restored"),
      }),
    );
    expect(controls.start).toHaveBeenCalledExactlyOnceWith(
      "delete",
      undefined,
      undefined,
      undefined,
    );
  });
  it("does not submit a cancelled confirmation", async () => {
    controls.confirm.mockResolvedValue(false);
    await action("Check & merge")();
    expect(controls.start).not.toHaveBeenCalled();
  });
  it("rejects confirmation invalidated by navigation, eligibility or unmount", async () => {
    let resolve!: (value: boolean) => void;
    controls.confirm.mockReturnValue(
      new Promise<boolean>((done) => {
        resolve = done;
      }),
    );
    const pending = action("Check & merge")();
    controls.cleanup();
    resolve(true);
    await pending;
    expect(controls.start).not.toHaveBeenCalled();
  });
  it("ignores repeated requests while confirmation is pending", async () => {
    let resolve!: (value: boolean) => void;
    controls.confirm.mockReturnValue(
      new Promise<boolean>((done) => {
        resolve = done;
      }),
    );
    const start = action("Check & merge");
    const first = start();
    await start();
    expect(controls.confirm).toHaveBeenCalledTimes(1);
    resolve(true);
    await first;
    expect(controls.start).toHaveBeenCalledTimes(1);
  });
  it("does not open approval while an action is busy", async () => {
    controls.busy = true;
    await action("Check & merge")();
    expect(controls.confirm).not.toHaveBeenCalled();
    expect(controls.start).not.toHaveBeenCalled();
  });
});
