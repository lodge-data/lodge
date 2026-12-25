import type { ReactElement } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { MergeLeftoversBanner } from "./MergeLeftoversBanner";
import type { MergeLeftovers, ProjectBranchRun } from "./api";

const controls = vi.hoisted(() => ({
  enterBranch: vi.fn(),
  canManage: true,
}));
vi.mock("@/lib/i18n", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/i18n")>()),
  useI18n: () => ({
    t: (text: string, values?: Record<string, unknown>) =>
      text.replace(/\{(\w+)\}/g, (_, key: string) => String(values?.[key])),
  }),
}));
vi.mock("./ProjectBranchContext", () => ({
  useProjectBranch: () => ({
    canManage: controls.canManage,
    enterBranch: controls.enterBranch,
  }),
}));

function recoveryRun(
  status: string,
  report: Record<string, unknown> = {},
): ProjectBranchRun {
  return {
    id: "recovery",
    project_id: "project",
    branch_id: "merged",
    action: "recover_leftovers",
    status,
    stage: status,
    progress: {},
    report,
    error: null,
    cancel_requested: false,
    requested_by: null,
    started_at: null,
    completed_at: null,
    created_at: "2026-11-01T00:00:00Z",
    updated_at: "2026-11-01T00:00:00Z",
    health: null,
  };
}

function render(
  leftovers: MergeLeftovers,
  {
    run,
    busy = false,
    onRecover = vi.fn(),
  }: {
    run?: ProjectBranchRun;
    busy?: boolean;
    onRecover?: () => void;
  } = {},
) {
  return MergeLeftoversBanner({ leftovers, run, busy, onRecover });
}

function texts(node: unknown): string[] {
  if (typeof node === "string" || typeof node === "number")
    return [String(node)];
  if (Array.isArray(node)) return node.flatMap(texts);
  if (node && typeof node === "object" && "props" in node) {
    return texts((node as ReactElement<{ children?: unknown }>).props.children);
  }
  return [];
}

function findButton(
  node: unknown,
  label: string,
): { onClick?: () => void; disabled?: boolean } | undefined {
  if (Array.isArray(node)) {
    for (const child of node) {
      const found = findButton(child, label);
      if (found) return found;
    }
  } else if (node && typeof node === "object" && "props" in node) {
    const { props } = node as ReactElement<{
      children?: unknown;
      onClick?: () => void;
      disabled?: boolean;
    }>;
    if (props.children === label && props.onClick) return props;
    return findButton(props.children, label);
  }
  return undefined;
}

describe("MergeLeftoversBanner", () => {
  beforeEach(() => {
    controls.enterBranch.mockReset().mockResolvedValue({ id: "recovered" });
    controls.canManage = true;
  });

  it("says how many changes the merge left out and that nothing was deleted", () => {
    const banner = render({
      changes: 33181,
      examples: ["Oregon", "Montana"],
      recovered_branch_id: null,
    });

    const shown = texts(banner).join("");
    expect(shown).toContain("33181 changes were not merged");
    expect(shown).toContain("Nothing was deleted.");
    expect(shown).toContain("Oregon, Montana and 33179 more");
  });

  it("starts the background recovery", () => {
    const onRecover = vi.fn();
    const banner = render(
      { changes: 4, examples: [], recovered_branch_id: null },
      { onRecover },
    );

    findButton(banner, "Recover as a branch")?.onClick?.();

    expect(onRecover).toHaveBeenCalledOnce();
  });

  it("cannot start a second recovery while one runs", () => {
    const banner = render(
      { changes: 4, examples: [], recovered_branch_id: null },
      { run: recoveryRun("running") },
    );

    expect(findButton(banner, "Recovering…")?.disabled).toBe(true);
    expect(findButton(banner, "Recover as a branch")).toBeUndefined();
  });

  it("opens the recovered branch and counts what could not be recovered", async () => {
    const banner = render(
      { changes: 7, examples: [], recovered_branch_id: "recovered" },
      {
        run: recoveryRun("succeeded", {
          unrecoverable_changes: 11980,
          unrecoverable_examples: ["season_of_team", "KenPom mapping"],
        }),
      },
    );

    const shown = texts(banner).join("");
    expect(shown).toContain(
      "11980 changes could not be recovered: their content no longer exists. They were set aside, not deleted.",
    );
    expect(shown).toContain("season_of_team, KenPom mapping and 11978 more");
    expect(findButton(banner, "Recover as a branch")).toBeUndefined();
    findButton(banner, "Open recovered branch")?.onClick?.();
    await vi.waitFor(() =>
      expect(controls.enterBranch).toHaveBeenCalledWith("recovered"),
    );
  });

  it("still reports a recovery that found every change unrecoverable", () => {
    const banner = render(
      { changes: 0, examples: [], recovered_branch_id: null },
      { run: recoveryRun("succeeded", { unrecoverable_changes: 3 }) },
    );

    const shown = texts(banner).join("");
    expect(shown).toContain("3 changes could not be recovered");
    expect(shown).not.toContain("changes were not merged");
    expect(findButton(banner, "Recover as a branch")).toBeUndefined();
  });

  it("offers no recovery to a viewer who cannot manage branches", () => {
    controls.canManage = false;

    const banner = render({
      changes: 4,
      examples: [],
      recovered_branch_id: null,
    });

    expect(findButton(banner, "Recover as a branch")).toBeUndefined();
  });

  it("renders nothing when the merge left nothing behind", () => {
    expect(
      render({ changes: 0, examples: [], recovered_branch_id: null }),
    ).toBeNull();
  });
});
