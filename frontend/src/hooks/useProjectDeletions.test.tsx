// @vitest-environment jsdom
import { act, createElement } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
const mocks = vi.hoisted(() => ({
  apiFetch: vi.fn(),
  toast: { message: vi.fn(), error: vi.fn(), success: vi.fn(), dismiss: vi.fn() },
}));
vi.mock("sonner", () => ({ toast: mocks.toast }));
vi.mock("@/api/client", () => ({ apiFetch: mocks.apiFetch, ApiRequestError: class extends Error {} }));
import { startProjectDeletion, useProjectDeletions } from "./useProjectDeletions";

let root: Root;
let element: HTMLDivElement;
const refresh = vi.fn(async () => {});
const removed = vi.fn();
function Harness({ userId = "user-a" }: { userId?: string }) {
  useProjectDeletions(userId, refresh, removed);
  return null;
}
beforeEach(() => {
  vi.useFakeTimers(); vi.clearAllMocks(); localStorage.clear();
  element = document.createElement("div"); document.body.append(element); root = createRoot(element);
  (globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
});
afterEach(async () => { await act(async () => root.unmount()); element.remove(); vi.useRealTimers(); });
const job = { id: "job-a", project_name: "Project A", phase: "Waiting for a worker", status: "queued", completed: 0, total: 0, records_deleted: false, error_text: null };

describe("project deletion progress", () => {
  it("restores progress and keeps Stop/Retry available until completion", async () => {
    let status = "queued";
    mocks.apiFetch.mockImplementation(async (path: string) => {
      if (path.endsWith("/cancel")) status = "cancelled";
      if (path.endsWith("/retry")) status = "queued";
      return { ...job, status, target_project_id: "project-a", records_deleted: status === "succeeded" };
    });
    await act(async () => root.render(createElement(Harness)));
    await act(async () => startProjectDeletion("project-a", "user-a"));
    await act(async () => vi.advanceTimersByTimeAsync(2000));
    expect(mocks.toast.message).toHaveBeenCalledWith("Deleting “Project A”", expect.objectContaining({ duration: Infinity }));
    const stopEvent = { preventDefault: vi.fn() };
    await act(async () => mocks.toast.message.mock.lastCall![1].action.onClick(stopEvent));
    await act(async () => vi.advanceTimersByTimeAsync(2000));
    expect(stopEvent.preventDefault).toHaveBeenCalledOnce();
    const retry = mocks.toast.error.mock.lastCall![1].action;
    expect(retry.label).toBe("Retry");
    const retryEvent = { preventDefault: vi.fn() };
    await act(async () => retry.onClick(retryEvent));
    await act(async () => vi.advanceTimersByTimeAsync(2000));
    expect(retryEvent.preventDefault).toHaveBeenCalledOnce();
    await act(async () => root.unmount()); root = createRoot(element); mocks.apiFetch.mockClear();
    await act(async () => root.render(createElement(Harness)));
    expect(mocks.apiFetch).toHaveBeenCalledWith("/projects/deletions/job-a");
    status = "succeeded";
    await act(async () => vi.advanceTimersByTimeAsync(2000));
    expect(mocks.toast.success).toHaveBeenCalledWith("Deleted “Project A”", expect.objectContaining({ action: undefined, duration: 5000 }));
    expect(JSON.parse(localStorage.getItem("lodge.projectDeletions.user-a")!)).toEqual([]);
    expect(refresh).toHaveBeenCalled();
    expect(removed).toHaveBeenCalledWith("project-a");
  });
  it("does not poll another user's saved deletion references", async () => {
    localStorage.setItem("lodge.projectDeletions.user-a", JSON.stringify(["private-job"]));
    await act(async () => root.render(createElement(Harness, { userId: "user-b" })));
    await act(async () => vi.advanceTimersByTimeAsync(4000));
    expect(mocks.apiFetch).not.toHaveBeenCalled();
  });
});
