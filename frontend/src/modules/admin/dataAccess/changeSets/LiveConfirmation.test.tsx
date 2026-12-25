// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { LiveConfirmation } from "./LiveConfirmation";

const api = vi.hoisted(() => ({ startWhoSeesWhat: vi.fn() }));
const jobs = vi.hoisted(() => ({ results: new Map<string, unknown>() }));
vi.mock("./api", () => api);
vi.mock("../jobState", () => ({
  running: () => false,
  useAccessJob: (_context: unknown, id: string | null) => ({
    job: id
      ? {
          id,
          kind: "check_access",
          status: "succeeded",
          processed: 1,
          result: jobs.results.get(id),
        }
      : null,
    error: "",
  }),
}));

const context = { projectId: "p1", tenantId: null };
const athletes = {
  key: "entity:athlete",
  singular: "athlete",
  plural: "athletes",
  total: 3,
};

const summary = (updating: boolean) => ({
  view: "summary",
  groups: [athletes],
  rules_applying: updating ? 1 : 0,
  records_on_hold: 0,
  warnings: [],
  preview_comparison: { change_set_id: "c1", mismatches: updating ? 1 : 0 },
  people: [
    {
      ref: "user:t",
      kind: "user",
      principal_id: "t",
      name: "Theo Harlan",
      email: null,
      role: null,
      administrator: false,
      groups: {
        "entity:athlete": updating
          ? { total: 3, count: 0, matches_preview: false, preview_count: 3 }
          : { total: 3, count: 3, matches_preview: true, preview_count: 3 },
      },
    },
  ],
});

let host: HTMLDivElement;
let root: ReturnType<typeof createRoot>;

beforeEach(() => {
  vi.useFakeTimers();
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
  api.startWhoSeesWhat.mockReset();
  jobs.results.clear();
});
afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
  vi.useRealTimers();
});

describe("LiveConfirmation", () => {
  it("hides interim differences and re-checks until the update settles", async () => {
    jobs.results.set("first", summary(true));
    jobs.results.set("second", summary(false));
    api.startWhoSeesWhat
      .mockResolvedValueOnce({ job_id: "first" })
      .mockResolvedValueOnce({ job_id: "second" });
    await act(async () =>
      root.render(<LiveConfirmation context={context} changeId="c1" />),
    );
    const button = host.querySelector("button")!;
    await act(async () => button.click());

    expect(host.textContent).toContain(
      "Access is still being updated. Checking again shortly.",
    );
    expect(host.textContent).not.toContain("The preview said");

    await act(async () => vi.advanceTimersByTimeAsync(5_000));

    expect(api.startWhoSeesWhat).toHaveBeenCalledTimes(2);
    expect(api.startWhoSeesWhat).toHaveBeenLastCalledWith(context, {
      view: "summary",
      change_set_id: "c1",
    });
    expect(host.textContent).toContain(
      "Live access matches what was approved, for every person.",
    );

    await act(async () => vi.advanceTimersByTimeAsync(30_000));
    expect(api.startWhoSeesWhat).toHaveBeenCalledTimes(2);
  });
});
