// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { expect, it, vi } from "vitest";
import { apiFetch } from "@/api/client";
import { useDatedHistories, type DatedHistories } from "./useDatedHistories";
vi.mock("@/api/client", () => ({ apiFetch: vi.fn() }));

it("loads every history when a type declares more than one request's property limit", async () => {
  const names = Array.from({ length: 65 }, (_, i) => `p${i}`);
  vi.mocked(apiFetch).mockImplementation(async (_path, options) => {
    const body = JSON.parse(options!.body as string);
    return { items: [{ entity_id: "entity", histories: Object.fromEntries(body.property_names.map((name: string) => [name, [{ value: name, timestamp: "2020-01-01", valid_from: "2020-01-01", valid_to: null }]])) }], histories_complete: true } as never;
  });
  const result: { state: DatedHistories } = { state: { status: "idle" } };
  function Probe() { result.state = useDatedHistories("project", "entity", names).state; return null; }
  const el = document.createElement("div"); const root = createRoot(el);
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  try {
    await act(async () => root.render(<Probe />));
    expect(apiFetch).toHaveBeenCalledTimes(3);
    expect(result.state.status).toBe("ready");
    if (result.state.status === "ready") {
      expect(Object.keys(result.state.histories)).toHaveLength(65);
      expect(result.state.histories.p64[0].value).toBe("p64");
      expect(result.state.complete).toBe(true);
    }
  } finally {
    await act(async () => root.unmount()); vi.clearAllMocks();
    Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: false });
  }
});

it("keeps the server's current value, every value when several hold at once", async () => {
  vi.mocked(apiFetch).mockResolvedValue({
    items: [{
      entity_id: "entity",
      histories: { occupation_category: [] },
      values: [
        { property_name: "occupation_category", value: ["Athlete", "Student"], observed_at: "2024-01-01T00:00:00Z" },
        { property_name: "location", value: null, observed_at: null },
      ],
    }],
    histories_complete: true,
  } as never);
  const result: { state: DatedHistories } = { state: { status: "idle" } };
  function Probe() { result.state = useDatedHistories("project", "entity", ["occupation_category", "location"]).state; return null; }
  const el = document.createElement("div"); const root = createRoot(el);
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  try {
    await act(async () => root.render(<Probe />));
    expect(result.state.status).toBe("ready");
    if (result.state.status === "ready") {
      expect(result.state.current).toEqual({
        occupation_category: { value: ["Athlete", "Student"], at: "2024-01-01T00:00:00Z" },
      });
    }
  } finally {
    await act(async () => root.unmount()); vi.clearAllMocks();
    Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: false });
  }
});
