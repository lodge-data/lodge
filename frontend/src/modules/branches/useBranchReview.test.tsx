// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type { ProjectBranchReview, ProjectBranchRun } from "./api";
import { useBranchReview } from "./useBranchReview";

const mocks = vi.hoisted(() => ({ review: vi.fn(), start: vi.fn(), run: vi.fn() }));
vi.mock("./api", () => ({ branchApi: mocks }));

type Hook = ReturnType<typeof useBranchReview>;
let hook: Hook;
let root: Root;
const onChanged = vi.fn(async () => undefined);
const query = {};

function Harness() {
  hook = useBranchReview("branch", query, onChanged);
  return null;
}

const run = (status: string, updated_at: string) =>
  ({ id: "run-1", status, updated_at, action: "commit" }) as ProjectBranchRun;
const review = (state: string, latest_run: ProjectBranchRun | null) =>
  ({ changes: [{ id: "change-1", state }], latest_run }) as unknown as ProjectBranchReview;

async function settle(ms: number) {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
}

beforeEach(async () => {
  vi.useFakeTimers();
  vi.clearAllMocks();
  mocks.review.mockResolvedValueOnce(review("staged", null));
  root = createRoot(document.createElement("div"));
  await act(async () => root.render(<Harness />));
  await settle(200);
});

afterEach(async () => {
  await act(async () => root.render(null));
  vi.useRealTimers();
});

it("reads the changes again when a review fetch is the first to see the run finish", async () => {
  // The run finishes between the review's read of the changes and of the run,
  // so that response pairs a finished run with changes still staged.
  mocks.start.mockResolvedValue(run("queued", "t1"));
  mocks.review
    .mockResolvedValueOnce(review("staged", run("succeeded", "t2")))
    .mockResolvedValue(review("committed", run("succeeded", "t2")));

  await act(async () => {
    await hook.start("commit", "Take on the border delay");
  });
  await settle(200);
  await settle(200);

  expect(hook.review?.changes[0]?.state).toBe("committed");
  expect(onChanged).toHaveBeenCalledTimes(1);
  expect(mocks.run).not.toHaveBeenCalled();
});

it("reads the changes again when the poll sees the run finish", async () => {
  mocks.start.mockResolvedValue(run("queued", "t1"));
  mocks.review
    .mockResolvedValueOnce(review("staged", run("running", "t1")))
    .mockResolvedValue(review("committed", run("succeeded", "t2")));
  mocks.run.mockResolvedValue(run("succeeded", "t2"));

  await act(async () => {
    await hook.start("commit", "Take on the border delay");
  });
  await settle(200);
  await settle(1000);
  await settle(200);

  expect(mocks.run).toHaveBeenCalledTimes(1);
  expect(hook.review?.changes[0]?.state).toBe("committed");
  expect(onChanged).toHaveBeenCalledTimes(1);
});

it("settles a run that start returns already finished", async () => {
  mocks.start.mockResolvedValue(run("succeeded", "t1"));
  mocks.review.mockResolvedValue(review("committed", run("succeeded", "t1")));

  await act(async () => {
    await hook.start("commit", "Take on the border delay");
  });
  await settle(200);

  expect(hook.review?.changes[0]?.state).toBe("committed");
  expect(onChanged).toHaveBeenCalledTimes(1);
});

it("does not report a change for a finished run that was already there on load", async () => {
  expect(hook.review?.changes[0]?.state).toBe("staged");
  mocks.review.mockResolvedValue(review("staged", run("succeeded", "t0")));
  await act(async () => hook.refresh());
  await settle(200);

  expect(onChanged).not.toHaveBeenCalled();
});
