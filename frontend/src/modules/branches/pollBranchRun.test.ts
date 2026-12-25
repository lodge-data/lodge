import { afterEach, describe, expect, it, vi } from "vitest";
import { branchApi, type ProjectBranchRun } from "./api";
import { pollBranchRun } from "./pollBranchRun";

vi.mock("./api", () => ({ branchApi: { run: vi.fn() } }));
afterEach(() => {
  vi.useRealTimers();
  vi.clearAllMocks();
});

describe("branch run polling", () => {
  it("never overlaps slow requests and stops on terminal status", async () => {
    vi.useFakeTimers();
    let resolve!: (run: ProjectBranchRun) => void;
    vi.mocked(branchApi.run).mockImplementationOnce(
      () =>
        new Promise((done) => {
          resolve = done;
        }),
    );
    const update = vi.fn();
    const stop = pollBranchRun("run", update, vi.fn());
    await vi.advanceTimersByTimeAsync(9000);
    expect(branchApi.run).toHaveBeenCalledTimes(1);
    resolve({ status: "stalled" } as ProjectBranchRun);
    await vi.advanceTimersByTimeAsync(0);
    vi.mocked(branchApi.run).mockResolvedValueOnce({
      status: "succeeded",
    } as ProjectBranchRun);
    await vi.advanceTimersByTimeAsync(9000);
    expect(branchApi.run).toHaveBeenCalledTimes(2);
    expect(update).toHaveBeenCalledTimes(2);
    stop();
  });
  it("aborts in-flight requests and suppresses late results on branch change", async () => {
    vi.useFakeTimers();
    let resolve!: (run: ProjectBranchRun) => void;
    vi.mocked(branchApi.run).mockImplementationOnce(
      () =>
        new Promise((done) => {
          resolve = done;
        }),
    );
    const update = vi.fn();
    const stop = pollBranchRun("run", update, vi.fn());
    await vi.advanceTimersByTimeAsync(1000);
    const signal = vi.mocked(branchApi.run).mock.calls[0][1];
    stop();
    expect(signal?.aborted).toBe(true);
    resolve({ status: "running" } as ProjectBranchRun);
    await vi.advanceTimersByTimeAsync(5000);
    expect(update).not.toHaveBeenCalled();
    expect(branchApi.run).toHaveBeenCalledTimes(1);
  });
  it("surfaces a failed poll and stops until an explicit retry", async () => {
    vi.useFakeTimers();
    const error = new Error("Network unavailable");
    vi.mocked(branchApi.run).mockRejectedValueOnce(error);
    const failed = vi.fn();
    const stop = pollBranchRun("run", vi.fn(), failed);
    await vi.advanceTimersByTimeAsync(9000);
    expect(failed).toHaveBeenCalledWith(error);
    expect(branchApi.run).toHaveBeenCalledTimes(1);
    stop();
  });
});
