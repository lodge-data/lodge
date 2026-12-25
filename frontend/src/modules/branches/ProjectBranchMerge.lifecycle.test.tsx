// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiRequestError } from "@/api/response";
import { TooltipProvider } from "@/components/ui/tooltip";
import { ProjectBranchChanges } from "./ProjectBranchChanges";
import { branchApi, type ProjectBranch } from "./api";

const controls = vi.hoisted(() => ({ confirm: vi.fn(), canManage: true }));
vi.mock("@/providers/ConfirmProvider", () => ({
  useConfirm: () => controls.confirm,
}));
vi.mock("./ProjectBranchContext", () => ({
  useProjectBranch: () => ({ canManage: controls.canManage }),
}));
vi.mock("./api", () => ({ branchApi: { review: vi.fn(), start: vi.fn() } }));

const branch = {
  id: "branch",
  status: "active",
  name: "Working branch",
} as ProjectBranch;
const review = {
  changes: [],
  checks: [],
  commit_id: "commit",
  has_staged: true,
  has_uncommitted: true,
  latest_run: null,
};
const refused = new ApiRequestError({
  status: 409,
  message: "refused",
  rawDetail: { code: "uncommitted_changes", uncommitted: 16 },
});
let host: HTMLDivElement;
let root: ReturnType<typeof createRoot>;
const render = (environment = branch) =>
  root.render(
    <TooltipProvider>
      <ProjectBranchChanges
        environment={environment}
        onEnvironmentChanged={async () => {}}
      />
    </TooltipProvider>,
  );
const button = (label: string) => {
  const result = Array.from(host.querySelectorAll("button")).find(
    (element) => element.textContent === label,
  );
  if (!result) throw new Error(`Missing button: ${label}`);
  return result;
};

beforeEach(async () => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  controls.canManage = true;
  controls.confirm.mockReset();
  vi.mocked(branchApi.review)
    .mockReset()
    .mockResolvedValue(review as never);
  vi.mocked(branchApi.start).mockReset();
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
  await act(async () => {
    render();
  });
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 180));
  });
});
afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: false });
});

describe("partial merge lifecycle", () => {
  it("resubmits the server count after the second confirmation despite its own busy state", async () => {
    controls.confirm.mockResolvedValue(true);
    vi.mocked(branchApi.start)
      .mockRejectedValueOnce(refused)
      .mockResolvedValueOnce({
        id: "run",
        status: "succeeded",
        action: "merge",
        stage: "completed",
        progress: {},
        report: {},
      } as never);
    await act(async () => button("Check & merge").click());
    expect(controls.confirm).toHaveBeenCalledTimes(2);
    expect(controls.confirm.mock.calls[1][0]).toEqual(
      expect.objectContaining({ confirmLabel: "Merge commit only" }),
    );
    expect(branchApi.start).toHaveBeenNthCalledWith(
      2,
      "branch",
      "merge",
      false,
      undefined,
      undefined,
      16,
    );
  });

  it("does not resubmit if permission changes during the second confirmation", async () => {
    let resolve!: (accepted: boolean) => void;
    controls.confirm.mockResolvedValueOnce(true).mockImplementationOnce(
      () =>
        new Promise<boolean>((done) => {
          resolve = done;
        }),
    );
    vi.mocked(branchApi.start).mockRejectedValueOnce(refused);
    await act(async () => button("Check & merge").click());
    expect(controls.confirm).toHaveBeenCalledTimes(2);
    controls.canManage = false;
    await act(async () => render());
    await act(async () => resolve(true));
    expect(branchApi.start).toHaveBeenCalledTimes(1);
  });

  it("does not resubmit after the second confirmation is cancelled", async () => {
    controls.confirm.mockResolvedValueOnce(true).mockResolvedValueOnce(false);
    vi.mocked(branchApi.start).mockRejectedValueOnce(refused);
    await act(async () => button("Check & merge").click());
    expect(controls.confirm).toHaveBeenCalledTimes(2);
    expect(branchApi.start).toHaveBeenCalledTimes(1);
  });

  it("does not resubmit after navigating to a different branch", async () => {
    let resolve!: (accepted: boolean) => void;
    controls.confirm.mockResolvedValueOnce(true).mockImplementationOnce(
      () =>
        new Promise<boolean>((done) => {
          resolve = done;
        }),
    );
    vi.mocked(branchApi.start).mockRejectedValueOnce(refused);
    await act(async () => button("Check & merge").click());
    await act(async () => render({ ...branch, id: "other" }));
    await act(async () => resolve(true));
    expect(branchApi.start).toHaveBeenCalledTimes(1);
  });
});
