// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { useResolutionRebase } from "./useResolutionRebase";

const mocks = vi.hoisted(() => ({
  rebaseResolution: vi.fn(),
  resolutionRun: vi.fn(),
}));
vi.mock("./api", () => ({ branchApi: mocks }));

type Hook = ReturnType<typeof useResolutionRebase>;
let hook: Hook;
let root: Root;
const onSettled = vi.fn();

function Harness({ branchId = "branch" }: { branchId?: string }) {
  hook = useResolutionRebase(branchId, onSettled);
  return null;
}

const resolutionRun = (status: string, error_text: string | null = null) => ({
  id: "rebase-run",
  status,
  error_text,
});

async function settle(ms: number) {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
}

beforeEach(async () => {
  vi.useFakeTimers();
  vi.clearAllMocks();
  root = createRoot(document.createElement("div"));
  await act(async () => root.render(<Harness />));
});

afterEach(async () => {
  await act(async () => root.render(null));
  vi.useRealTimers();
});

it("follows the queued rebase until it completes, then settles once", async () => {
  mocks.rebaseResolution.mockResolvedValue({
    run_id: "rebase-run",
    status: "queued",
  });
  mocks.resolutionRun
    .mockResolvedValueOnce(resolutionRun("running"))
    .mockResolvedValueOnce(resolutionRun("completed"));

  await act(async () => {
    await hook.start();
  });
  expect(mocks.rebaseResolution).toHaveBeenCalledWith("branch");
  expect(hook.busy).toBe(true);
  await settle(0);
  expect(hook.rebase?.status).toBe("running");
  expect(onSettled).not.toHaveBeenCalled();
  await settle(2000);

  expect(hook.rebase?.status).toBe("completed");
  expect(hook.busy).toBe(false);
  expect(onSettled).toHaveBeenCalledTimes(1);
  await settle(10000);
  expect(mocks.resolutionRun).toHaveBeenCalledTimes(2);
});

it("reports a rebase the server refused without polling", async () => {
  mocks.rebaseResolution.mockRejectedValue(
    new Error(
      "The branch's resolution already builds on Main's current revision.",
    ),
  );

  await act(async () => {
    await hook.start();
  });
  await settle(5000);

  expect(hook.error).toContain("already builds on Main");
  expect(hook.rebase).toBeUndefined();
  expect(hook.busy).toBe(false);
  expect(mocks.resolutionRun).not.toHaveBeenCalled();
});

it("keeps polling through a failed poll and shows the run's failure", async () => {
  mocks.rebaseResolution.mockResolvedValue({
    run_id: "rebase-run",
    status: "queued",
  });
  mocks.resolutionRun
    .mockRejectedValueOnce(new Error("network down"))
    .mockResolvedValueOnce(resolutionRun("failed", "ruled distinct on Main"));

  await act(async () => {
    await hook.start();
  });
  await settle(0);
  expect(hook.error).toBe("network down");
  await settle(2000);

  expect(hook.error).toBeUndefined();
  expect(hook.rebase?.status).toBe("failed");
  expect(hook.rebase?.error_text).toBe("ruled distinct on Main");
  expect(onSettled).toHaveBeenCalledTimes(1);
});

it("forgets a rebase when the review moves to another branch", async () => {
  mocks.rebaseResolution.mockResolvedValue({
    run_id: "rebase-run",
    status: "queued",
  });
  mocks.resolutionRun.mockResolvedValue(resolutionRun("running"));
  await act(async () => {
    await hook.start();
  });
  await settle(0);
  expect(mocks.resolutionRun).toHaveBeenCalledTimes(1);
  await act(async () => root.render(<Harness branchId="other" />));
  await settle(4000);

  expect(hook.rebase).toBeUndefined();
  expect(hook.busy).toBe(false);
  expect(mocks.resolutionRun).toHaveBeenCalledTimes(1);
});
