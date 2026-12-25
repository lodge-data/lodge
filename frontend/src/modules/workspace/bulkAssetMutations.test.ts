import { describe, expect, it, vi } from "vitest";

import { runBulkAssetMutations } from "./bulkAssetMutations";

describe("runBulkAssetMutations", () => {
  it("bounds concurrent writes and reports settled progress", async () => {
    let active = 0;
    let peak = 0;
    const release: Array<() => void> = [];
    const perform = vi.fn(async () => {
      active += 1;
      peak = Math.max(peak, active);
      await new Promise<void>((resolve) => release.push(resolve));
      active -= 1;
    });
    const progress: number[] = [];
    const pending = runBulkAssetMutations(
      [1, 2, 3, 4, 5],
      perform,
      (completed) => progress.push(completed),
      2,
    );

    await vi.waitFor(() => expect(release).toHaveLength(2));
    release.splice(0, 2).forEach((resolve) => resolve());
    await vi.waitFor(() => expect(release).toHaveLength(2));
    release.splice(0, 2).forEach((resolve) => resolve());
    await vi.waitFor(() => expect(release).toHaveLength(1));
    release.shift()?.();

    await expect(pending).resolves.toEqual({
      succeeded: 5,
      failed: 0,
      firstError: null,
    });
    expect(peak).toBe(2);
    expect(progress).toEqual([2, 4, 5]);
  });

  it("continues after failures and keeps the first useful error", async () => {
    const result = await runBulkAssetMutations(
      [1, 2, 3],
      async (value) => {
        if (value > 1) throw new Error(`failed ${value}`);
      },
      () => {},
      2,
    );

    expect(result).toEqual({
      succeeded: 1,
      failed: 2,
      firstError: "failed 2",
    });
  });

  it("settles synchronous failures instead of abandoning the batch", async () => {
    const progress: number[] = [];
    const result = await runBulkAssetMutations(
      [1, 2],
      (value) => {
        if (value === 1) throw new Error("sync failure");
        return Promise.resolve();
      },
      (completed) => progress.push(completed),
    );

    expect(result).toEqual({
      succeeded: 1,
      failed: 1,
      firstError: "sync failure",
    });
    expect(progress).toEqual([2]);
  });

  it("rejects an invalid concurrency before starting work", async () => {
    const perform = vi.fn(async () => undefined);

    await expect(
      runBulkAssetMutations([1], perform, () => {}, 0),
    ).rejects.toBeInstanceOf(RangeError);
    expect(perform).not.toHaveBeenCalled();
  });
});
