// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { LibraryCleanupProgress } from "@/modules/library/LibraryCleanupProgress";
import { LibraryJobsButton } from "@/modules/library/LibraryJobsButton";
import { cleanupJobs, type CleanupJob } from "@/modules/library/cleanupJobs";
import { libraryApi } from "@/modules/library/api";

vi.mock("@/modules/library/cleanupJobs", () => ({
  cleanupTerminal: (status: string) =>
    ["succeeded", "failed", "cancelled"].includes(status),
  cleanupJobs: { list: vi.fn(), read: vi.fn(), command: vi.fn() },
}));
vi.mock("@/modules/library/api", () => ({
  libraryApi: { transfers: vi.fn() },
}));
vi.mock("@/modules/branches/ProjectBranchContext", () => ({
  useProjectBranch: () => ({ activeEnvironment: null }),
}));
vi.mock("@/modules/library/RunHealthPanel", () => ({
  RunHealthPanel: () => null,
}));
vi.mock("@/lib/i18n", async (importOriginal) => ({
  ...(await importOriginal<object>()),
  useI18n: () => ({
    t: (value: string) => value,
    formatNumber: String,
    formatCompactNumber: String,
    formatRelativeTime: String,
    formatDate: String,
    formatDateTime: String,
  }),
}));

const jobTypeTab = (label: string) =>
  [
    ...document.querySelectorAll<HTMLButtonElement>(
      '[aria-label="Job type"] button',
    ),
  ].find((button) => button.textContent === label);

let host: HTMLDivElement;
let root: Root;
const initial: CleanupJob = {
  id: "owned-job",
  project_id: "project",
  table_id: "deleted-table",
  kind: "storage_cleanup",
  status: "running",
  phase: "Removing unused table storage",
  completed: 3,
  total: null,
  cancel_requested: false,
  error: null,
  created_at: "2026-10-22T12:00:00Z",
  finished_at: null,
};
beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  vi.mocked(cleanupJobs.read).mockReset();
  vi.mocked(cleanupJobs.command).mockReset();
  vi.mocked(cleanupJobs.list).mockReset();
  vi.mocked(libraryApi.transfers).mockResolvedValue([]);
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
});
afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
});
async function click(label: string) {
  await act(async () =>
    [...host.querySelectorAll("button")]
      .find((button) => button.textContent === label)!
      .click(),
  );
}
it("keeps unknown totals indeterminate and ignores stale polls after cancel/retry", async () => {
  const pending: ((job: CleanupJob) => void)[] = [];
  vi.mocked(cleanupJobs.read).mockImplementation(
    () => new Promise((resolve) => pending.push(resolve)),
  );
  vi.mocked(cleanupJobs.command).mockImplementation(
    async (_project, _job, command) => ({
      ...initial,
      status: command === "cancel" ? "cancelled" : "queued",
      phase:
        command === "cancel" ? "Cleanup cancelled" : "Waiting for a worker",
    }),
  );
  const updated = vi.fn();
  await act(async () =>
    root.render(
      <LibraryCleanupProgress
        projectId="project"
        initial={initial}
        onUpdate={updated}
      />,
    ),
  );
  expect(host.querySelector("progress")!.hasAttribute("value")).toBe(false);
  expect(host.textContent).toContain("3 checked");
  expect(host.textContent).not.toContain("3/0");
  expect(host.textContent).not.toContain("Download");
  await click("Cancel");
  expect(cleanupJobs.command).toHaveBeenLastCalledWith(
    "project",
    "owned-job",
    "cancel",
  );
  expect(host.textContent).toContain("Cleanup cancelled");
  await act(async () => pending[0](initial));
  expect(host.textContent).toContain("Cleanup cancelled");
  await click("Retry cleanup");
  expect(cleanupJobs.command).toHaveBeenLastCalledWith(
    "project",
    "owned-job",
    "retry",
  );
  expect(host.textContent).toContain("Waiting for a worker");
  expect(host.querySelector("progress")!.hasAttribute("value")).toBe(false);
  await act(async () =>
    pending[1]({ ...initial, status: "cancelled", phase: "Old response" }),
  );
  expect(host.textContent).not.toContain("Old response");
});
it("retains a command failure after the fresh status read succeeds", async () => {
  vi.mocked(cleanupJobs.read).mockResolvedValue({
    ...initial,
    status: "failed",
    phase: "Cleanup failed",
  });
  vi.mocked(cleanupJobs.command).mockRejectedValue(
    new Error("Cleanup access changed; refresh and try again"),
  );
  await act(async () =>
    root.render(
      <LibraryCleanupProgress
        projectId="project"
        initial={{ ...initial, status: "failed" }}
        onUpdate={() => undefined}
      />,
    ),
  );
  await click("Retry cleanup");
  expect(host.querySelector('[role="alert"]')!.textContent).toContain(
    "Cleanup access changed; refresh and try again",
  );
});
it("opens cleanup progress from Jobs without offering cleanup to read-only viewers", async () => {
  vi.mocked(cleanupJobs.list).mockResolvedValue({ jobs: [initial], total: 1 });
  vi.mocked(cleanupJobs.read).mockResolvedValue({
    ...initial,
    status: "succeeded",
    phase: "Storage checked",
  });
  await act(async () =>
    root.render(
      <LibraryJobsButton
        projectId="project"
        canCleanup={false}
        onSelect={vi.fn()}
      />,
    ),
  );
  await act(async () =>
    host
      .querySelector<HTMLButtonElement>('button[aria-label="Running tasks"]')!
      .click(),
  );
  expect(jobTypeTab("Copies and downloads")).toBeTruthy();
  expect(jobTypeTab("Storage cleanup")).toBeUndefined();
  expect(cleanupJobs.list).not.toHaveBeenCalled();
  await act(async () =>
    root.render(
      <LibraryJobsButton projectId="project" canCleanup onSelect={vi.fn()} />,
    ),
  );
  await act(async () => jobTypeTab("Storage cleanup")!.click());
  expect(cleanupJobs.list).toHaveBeenCalledWith(
    "project",
    0,
    expect.any(AbortSignal),
  );
  await act(async () =>
    [...document.querySelectorAll<HTMLButtonElement>("table button")]
      .find((button) => button.textContent === "Storage cleanup")!
      .click(),
  );
  expect(
    document.querySelector('[aria-label="Storage cleanup progress"]')!
      .textContent,
  ).toContain("Storage checked");
});
