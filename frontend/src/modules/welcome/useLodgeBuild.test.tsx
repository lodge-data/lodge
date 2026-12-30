// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import type { LodgeBuild } from "./useLodgeBuild";

const { apiFetch, reattachToRun, setMessages } = vi.hoisted(() => ({
  setMessages: vi.fn(),
  apiFetch: vi.fn(),
  reattachToRun: vi.fn(),
}));
vi.mock("@/api/client", async (original) => ({ ...(await original<object>()), apiFetch }));
vi.mock("@/hooks/useResearchStream", () => ({
  useResearchStream: () => ({
    messages: [
      { id: "1", role: "assistant", blocks: [{ type: "error", kind: "network", message: "Lost" }] },
    ],
    isStreaming: false,
    startResearch: vi.fn(),
    stopResearch: vi.fn(),
    reattachToRun,
    appendSteeringMessage: vi.fn(),
    setMessages,
  }),
}));

const { useLodgeBuild } = await import("./useLodgeBuild");

let root: Root;
let build: LodgeBuild;
function Page() {
  build = useLodgeBuild("project", "chat", true);
  return null;
}

beforeEach(async () => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  vi.useFakeTimers();
  apiFetch.mockRejectedValue(new Error("unreachable"));
  root = createRoot(document.createElement("div"));
  await act(async () => root.render(<Page />));
});

afterEach(async () => {
  await act(async () => root.unmount());
  vi.useRealTimers();
});

const wait = () => act(async () => void (await vi.advanceTimersByTimeAsync(3_000)));

it("keeps reconnecting while Lodge is away, then offers to go on when the run is gone", async () => {
  await wait();
  expect(build.reconnecting).toBe(true);

  apiFetch.mockResolvedValue([]);
  reattachToRun.mockResolvedValue(false);
  await wait();
  expect(build.reconnecting).toBe(false);
  expect(build.failed).toBe("Lost");
});

it("is not the person's turn while their file is on its way", async () => {
  await wait();
  let answer: (rows: unknown[]) => void = () => undefined;
  apiFetch.mockReturnValue(new Promise((resolve) => (answer = resolve)));
  let sent: Promise<void> = Promise.resolve();
  await act(async () => void (sent = build.replyWithFiles("Here is the file.", [])));
  expect(build.phase).toBe("working");
  await act(async () => {
    answer([]);
    await sent;
  });
  expect(build.phase).toBe("waiting");
});

it("keeps what stopped a turn out of the conversation, since the page says it", () => {
  expect(build.messages).toEqual([{ id: "1", role: "assistant", blocks: [] }]);
});

it.each([
  ["lodge_update", "working", null],
  ["connector_import", "working", null],
  ["input_request", "waiting", "Lost"],
])("while the chat waits for %s it is %s", async (kind, phase, failed) => {
  await act(async () => root.unmount());
  apiFetch.mockImplementation(async (path: string) =>
    path.endsWith("/active") ? { active: false, waiting_for: kind } : [],
  );
  reattachToRun.mockResolvedValue(false);
  root = createRoot(document.createElement("div"));
  await act(async () => root.render(<Page />));
  await wait();
  expect(build.phase).toBe(phase);
  expect(build.failed).toBe(failed);
});

it("is not the person's turn until Lodge has said the build is over", async () => {
  await act(async () => root.unmount());
  let answer: (status: unknown) => void = () => undefined;
  apiFetch.mockImplementation((path: string) =>
    path.endsWith("/active")
      ? new Promise((resolve) => (answer = resolve))
      : Promise.resolve([]),
  );
  reattachToRun.mockResolvedValue(false);
  root = createRoot(document.createElement("div"));
  await act(async () => root.render(<Page />));
  expect(build.phase).toBe("working");
  await act(async () => answer({ active: false, waiting_for: null }));
  expect(build.phase).toBe("waiting");
});
