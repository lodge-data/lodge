// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ApiRequestError } from "@/api/response";
import type { WorkspaceCommandResult } from "@/modules/research-agent/workspaceCommandTypes";
import {
  PREVIEW_RUN_POLL_MS,
  useAppPreviewRunRequests,
} from "./useAppPreviewRunRequests";

const mocks = vi.hoisted(() => ({ claim: vi.fn() }));

vi.mock("./api", () => ({ claimAppPreviewRequest: mocks.claim }));

let runCommanded: (revision: number) => Promise<WorkspaceCommandResult>;
let root: Root;
let visibility: DocumentVisibilityState;

function Harness({
  run,
  enabled = true,
}: {
  run: (revision: number) => Promise<WorkspaceCommandResult>;
  enabled?: boolean;
}) {
  runCommanded = useAppPreviewRunRequests({ workspaceId: "app-1", enabled, run });
  return null;
}

async function mount(
  run: (revision: number) => Promise<WorkspaceCommandResult>,
  enabled = true,
) {
  await act(async () => root.render(<Harness run={run} enabled={enabled} />));
}

async function advance(ms: number) {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
}

beforeEach(() => {
  vi.useFakeTimers();
  visibility = "visible";
  vi.spyOn(document, "visibilityState", "get").mockImplementation(() => visibility);
  mocks.claim.mockReset();
  root = createRoot(document.createElement("div"));
});

afterEach(async () => {
  await act(async () => root.render(null));
  vi.useRealTimers();
  vi.restoreAllMocks();
});

it("runs a queued agent revision with no chat stream involved", async () => {
  mocks.claim
    .mockResolvedValueOnce({ request: null })
    .mockResolvedValueOnce({
      request: { revision: 12, steps: [{ do: "click", on: "Rosters" }] },
    })
    .mockResolvedValue({ request: null });
  const run = vi.fn().mockResolvedValue({ ok: true });

  await mount(run);
  expect(mocks.claim).toHaveBeenCalledWith("app-1");
  expect(run).not.toHaveBeenCalled();

  await advance(PREVIEW_RUN_POLL_MS);

  expect(run).toHaveBeenCalledTimes(1);
  expect(run).toHaveBeenCalledWith(12, [{ do: "click", on: "Rosters" }]);
});

it("builds a revision once when the live chat command and the claim both deliver it", async () => {
  let finish: (result: WorkspaceCommandResult) => void = () => {};
  const run = vi.fn(
    () => new Promise<WorkspaceCommandResult>((resolve) => (finish = resolve)),
  );
  mocks.claim.mockResolvedValue({ request: null });
  await mount(run);
  mocks.claim.mockResolvedValueOnce({ request: { revision: 4 } });

  await advance(PREVIEW_RUN_POLL_MS);
  let live: Promise<WorkspaceCommandResult> = Promise.resolve({ ok: false });
  await act(async () => {
    live = runCommanded(4);
  });
  await act(async () => finish({ ok: true }));

  await expect(live).resolves.toEqual({ ok: true });
  expect(run).toHaveBeenCalledTimes(1);
});

it("consumes the queued request when the live chat command runs first", async () => {
  mocks.claim.mockResolvedValueOnce({ request: null });
  const run = vi.fn().mockResolvedValue({ ok: true });
  await mount(run);
  mocks.claim
    .mockResolvedValueOnce({ request: { revision: 6 } })
    .mockResolvedValue({ request: null });

  await act(async () => {
    await runCommanded(6);
  });
  await advance(PREVIEW_RUN_POLL_MS * 2);

  expect(run).toHaveBeenCalledTimes(1);
  expect(run).toHaveBeenCalledWith(6, []);
});

it("runs the newer queued revision when the live command is behind it", async () => {
  mocks.claim.mockResolvedValueOnce({ request: null });
  const run = vi.fn().mockResolvedValue({ ok: true });
  await mount(run);
  mocks.claim
    .mockResolvedValueOnce({ request: { revision: 9 } })
    .mockResolvedValue({ request: null });

  await act(async () => {
    await runCommanded(8);
  });

  expect(run).toHaveBeenCalledTimes(1);
  expect(run).toHaveBeenCalledWith(9, []);
});

it("still runs a live command when the claim route is unreachable", async () => {
  mocks.claim.mockResolvedValueOnce({ request: null });
  const run = vi.fn().mockResolvedValue({ ok: true });
  await mount(run);
  mocks.claim.mockRejectedValue(new ApiRequestError({ status: 503, message: "down" }));

  await act(async () => {
    await runCommanded(3);
  });

  expect(run).toHaveBeenCalledWith(3, []);
});

it("does not claim while the page is hidden and claims as soon as it shows", async () => {
  visibility = "hidden";
  mocks.claim.mockResolvedValue({ request: { revision: 2 } });
  const run = vi.fn().mockResolvedValue({ ok: true });
  await mount(run);
  await advance(PREVIEW_RUN_POLL_MS * 3);
  expect(mocks.claim).not.toHaveBeenCalled();

  visibility = "visible";
  await act(async () => {
    document.dispatchEvent(new Event("visibilitychange"));
  });

  expect(run).toHaveBeenCalledWith(2, []);
});

it("stops polling once access to the workspace is gone", async () => {
  mocks.claim.mockRejectedValue(new ApiRequestError({ status: 403, message: "denied" }));
  const run = vi.fn();
  await mount(run);

  await advance(PREVIEW_RUN_POLL_MS * 3);

  expect(mocks.claim).toHaveBeenCalledTimes(1);
  expect(run).not.toHaveBeenCalled();
});

it("keeps polling through a transient failure", async () => {
  mocks.claim
    .mockRejectedValueOnce(new ApiRequestError({ status: 503, message: "busy" }))
    .mockResolvedValue({ request: { revision: 8 } });
  const run = vi.fn().mockResolvedValue({ ok: true });
  await mount(run);

  await advance(PREVIEW_RUN_POLL_MS);

  expect(run).toHaveBeenCalledWith(8, []);
});

it("never claims for a viewer who cannot edit the app", async () => {
  const run = vi.fn();
  await mount(run, false);

  await advance(PREVIEW_RUN_POLL_MS * 2);

  expect(mocks.claim).not.toHaveBeenCalled();
});
