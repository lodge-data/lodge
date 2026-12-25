// @vitest-environment jsdom
import { act } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { mount } from "@/components/ui/__tests__/mount";
import type { ManagedPipelineRunEventRead } from "./api";
import { useRunEvents, type RunEventsState } from "./useRunEvents";

const listPipelineRunEvents = vi.hoisted(() => vi.fn());

vi.mock("./api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./api")>()),
  listPipelineRunEvents,
}));

function event(index: number): ManagedPipelineRunEventRead {
  return {
    id: `event-${index}`,
    run_id: "run",
    project_id: "project",
    node_key: "asana",
    kind: "node.progress",
    payload: {},
    emitted_at: new Date(Date.UTC(2026, 10, 11, 5, 0, index)).toISOString(),
  } as ManagedPipelineRunEventRead;
}

function range(from: number, to: number) {
  return Array.from({ length: to - from }, (_, offset) => event(from + offset));
}

let state: RunEventsState | null = null;

function Probe({ terminal, nodeKey }: { terminal: boolean; nodeKey?: string }) {
  state = useRunEvents("run", { terminal, limit: 3, intervalMs: 1000, nodeKey });
  return null;
}

const ids = () => state?.events?.map((item) => item.id);

afterEach(() => {
  vi.useRealTimers();
  listPipelineRunEvents.mockReset();
  state = null;
});

describe("useRunEvents", () => {
  it("shows the newest page and pages back to the first event", async () => {
    listPipelineRunEvents.mockImplementation(
      async (_run: string, { before }: { before?: string } = {}) => {
        if (before === undefined) return range(4, 7);
        if (before === "event-4") return range(1, 4);
        if (before === "event-1") return range(0, 1);
        return [];
      },
    );
    await mount(<Probe terminal />);
    expect(ids()).toEqual(["event-4", "event-5", "event-6"]);
    expect(state?.hasEarlier).toBe(true);

    await act(async () => state?.loadEarlier());
    expect(ids()).toEqual(range(1, 7).map((item) => item.id));
    expect(state?.hasEarlier).toBe(true);

    await act(async () => state?.loadEarlier());
    expect(ids()).toEqual(range(0, 7).map((item) => item.id));
    expect(state?.hasEarlier).toBe(false);
    expect(listPipelineRunEvents).toHaveBeenLastCalledWith("run", {
      limit: 3,
      nodeKey: undefined,
      before: "event-1",
    });
  });

  it("offers nothing earlier when the first page is not full", async () => {
    listPipelineRunEvents.mockResolvedValue(range(0, 2));
    await mount(<Probe terminal />);
    expect(ids()).toEqual(["event-0", "event-1"]);
    expect(state?.hasEarlier).toBe(false);
  });

  it("keeps every event read once a live run moves past the earlier pages", async () => {
    vi.useFakeTimers();
    let newestFrom = 4;
    listPipelineRunEvents.mockImplementation(
      async (_run: string, { before }: { before?: string } = {}) =>
        before === "event-4" ? range(1, 4) : range(newestFrom, newestFrom + 3),
    );
    await mount(<Probe terminal={false} />);
    await act(async () => state?.loadEarlier());
    expect(ids()).toEqual(range(1, 7).map((item) => item.id));

    newestFrom = 6;
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1000);
    });
    expect(ids()).toEqual(range(1, 9).map((item) => item.id));
  });

  it("reads one step's events when given a step", async () => {
    listPipelineRunEvents.mockResolvedValue(range(0, 1));
    await mount(<Probe terminal nodeKey="asana" />);
    expect(listPipelineRunEvents).toHaveBeenCalledWith("run", { limit: 3, nodeKey: "asana" });
  });
});
