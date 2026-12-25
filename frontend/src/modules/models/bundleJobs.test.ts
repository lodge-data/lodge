import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const { apiFetch } = vi.hoisted(() => ({ apiFetch: vi.fn() }));

vi.mock("@/api/client", async () => {
  const { ApiRequestError } = await vi.importActual<typeof import("@/api/response")>(
    "@/api/response",
  );
  return { ApiRequestError, apiFetch };
});

import { ApiRequestError } from "@/api/client";
import {
  awaitBundleJob,
  bundleJobPercent,
  isBundleJobCancelled,
  cancelBundleJob,
  jobVersion,
  type ModelBundleJob,
} from "./bundleJobs";

function job(overrides: Partial<ModelBundleJob> = {}): ModelBundleJob {
  return {
    id: "j1",
    model_id: "m1",
    operation: "register_file",
    status: "queued",
    phase: "Waiting for a worker",
    bytes_done: 0,
    bytes_total: null,
    cancel_requested: false,
    error: null,
    model_version: null,
    source_revision: null,
    created_at: "2026-11-15T00:00:00Z",
    completed_at: null,
    ...overrides,
  };
}

beforeEach(() => {
  apiFetch.mockReset();
  vi.useFakeTimers();
});

afterEach(() => {
  vi.useRealTimers();
});

describe("awaitBundleJob", () => {
  it("polls a queued job until it succeeds and reports each state", async () => {
    apiFetch
      .mockResolvedValueOnce(job({ status: "running", bytes_done: 30, bytes_total: 90 }))
      .mockResolvedValueOnce(
        job({
          status: "succeeded",
          bytes_done: 90,
          bytes_total: 90,
          model_version: { id: "v1" } as ModelBundleJob["model_version"],
        }),
      );
    const seen: number[] = [];

    const waiting = awaitBundleJob(job(), (next) => seen.push(bundleJobPercent(next)));
    await vi.advanceTimersByTimeAsync(2500);
    const done = await waiting;

    expect(apiFetch).toHaveBeenCalledWith("/models/m1/bundle-jobs/j1", { signal: undefined });
    expect(seen).toEqual([0, 33, 100]);
    expect(jobVersion(done).id).toBe("v1");
  });

  it("turns a failed job into the error the request used to answer with", async () => {
    apiFetch.mockResolvedValueOnce(
      job({
        status: "failed",
        error: { code: "source_revision_conflict", message: "Reload", status: 409 },
      }),
    );

    const waiting = awaitBundleJob(job());
    const outcome = expect(waiting).rejects.toMatchObject({
      status: 409,
      rawDetail: { code: "source_revision_conflict", message: "Reload" },
    });
    await vi.advanceTimersByTimeAsync(1000);
    await outcome;
  });

  it("reports a cancelled job as a refusal", async () => {
    const error = await awaitBundleJob(job({ status: "cancelled" })).catch((e) => e);

    expect(isBundleJobCancelled(error)).toBe(true);

    expect(error).toBeInstanceOf(ApiRequestError);
    expect(error.status).toBe(409);
    expect(error.rawDetail).toEqual({ code: "bundle_job_cancelled" });
  });

  it("rides out a few failed polls but not a lasting outage", async () => {
    apiFetch
      .mockRejectedValueOnce(new Error("offline"))
      .mockResolvedValueOnce(job({ status: "succeeded" }));
    const recovered = awaitBundleJob(job());
    await vi.advanceTimersByTimeAsync(2500);
    await expect(recovered).resolves.toMatchObject({ status: "succeeded" });

    apiFetch.mockReset();
    apiFetch.mockRejectedValue(new Error("offline"));
    const lost = awaitBundleJob(job());
    const outcome = expect(lost).rejects.toThrow("offline");
    await vi.advanceTimersByTimeAsync(10_000);
    await outcome;
  });

  it("stops waiting when aborted", async () => {
    const controller = new AbortController();
    const waiting = awaitBundleJob(job(), undefined, controller.signal);
    const outcome = expect(waiting).rejects.toMatchObject({ name: "AbortError" });

    controller.abort();
    await outcome;
    expect(apiFetch).not.toHaveBeenCalled();
  });
});

describe("bundle job helpers", () => {
  it("measures progress only once the job knows its size", () => {
    expect(bundleJobPercent(job())).toBe(0);
    expect(bundleJobPercent(job({ status: "succeeded" }))).toBe(100);
    expect(bundleJobPercent(job({ bytes_done: 50, bytes_total: 200 }))).toBe(25);
  });

  it("refuses a succeeded job whose version is gone", () => {
    expect(() => jobVersion(job({ status: "succeeded" }))).toThrow(ApiRequestError);
  });

  it("asks the server to cancel the job", async () => {
    apiFetch.mockResolvedValueOnce(job({ cancel_requested: true }));

    await cancelBundleJob(job());

    expect(apiFetch).toHaveBeenCalledWith("/models/m1/bundle-jobs/j1/cancel", { method: "POST" });
  });
});
