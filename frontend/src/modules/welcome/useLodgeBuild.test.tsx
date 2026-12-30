// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import type { LodgeBuild } from "./useLodgeBuild";

const { apiFetch, reattachToRun } = vi.hoisted(() => ({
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
    setMessages: vi.fn(),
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
