// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { WhoSeesWhat } from "./WhoSeesWhat";

const api = vi.hoisted(() => ({
  fetchChange: vi.fn(),
  fetchChanges: vi.fn(),
  decideChange: vi.fn(),
  revertChange: vi.fn(),
  explainPerson: vi.fn(),
  explainRecord: vi.fn(),
  startWhoSeesWhat: vi.fn(),
}));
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

let host: HTMLDivElement;
let root: ReturnType<typeof createRoot>;

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
  Object.values(api).forEach((fn) => fn.mockReset());
  jobs.results.clear();
});
afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
});

const click = async (label: string) => {
  const target = Array.from(host.querySelectorAll("button")).find(
    (item) => item.textContent === label,
  );
  expect(target, label).toBeDefined();
  await act(async () => target!.click());
};

describe("WhoSeesWhat", () => {
  it("reads live access per person and explains one person's records", async () => {
    api.fetchChanges.mockResolvedValue({ change_sets: [] });
    jobs.results.set("summary", {
      view: "summary",
      groups: [athletes],
      rules_applying: 0,
      records_on_hold: 0,
      people: [
        {
          ref: "user:t",
          kind: "user",
          principal_id: "t",
          name: "Theo Harlan",
          email: null,
          role: "Coach",
          administrator: false,
          groups: { "entity:athlete": { total: 3, count: 1 } },
        },
      ],
      warnings: [
        {
          code: "grant_gives_no_keys",
          message:
            "The rule “Managers see their athletes” gives nobody access: no approved input yet.",
        },
      ],
    });
    jobs.results.set("person", {
      view: "person",
      groups: [athletes],
      rules_applying: 0,
      records_on_hold: 0,
      person: { name: "Theo Harlan", role: "Coach" },
      records: [
        {
          id: "a1",
          name: "Ann Lee",
          group: "entity:athlete",
          can_open: true,
          reason: "they manage this athlete",
        },
      ],
    });
    api.startWhoSeesWhat.mockImplementation(
      async (_c, request: { view: string }) => ({ job_id: request.view }),
    );
    await act(async () =>
      root.render(<WhoSeesWhat context={context} canDecide canCheck />),
    );
    expect(host.textContent).toContain(
      "No access changes have been drafted in this project.",
    );
    await click("Check");
    expect(api.startWhoSeesWhat).toHaveBeenCalledWith(context, {
      view: "summary",
    });
    expect(host.textContent).toContain("Theo Harlan sees 1 of 3 athletes.");
    expect(host.textContent).toContain(
      "The rule “Managers see their athletes” gives nobody access: no approved input yet.",
    );
    await click("Check their records");
    expect(api.startWhoSeesWhat).toHaveBeenCalledWith(context, {
      view: "person",
      principal_kind: "user",
      principal_id: "t",
    });
    expect(host.textContent).toContain(
      "Can open it because they manage this athlete.",
    );
  });

  it("still names each person when no rule restricts any records", async () => {
    api.fetchChanges.mockResolvedValue({ change_sets: [] });
    jobs.results.set("summary", {
      view: "summary",
      groups: [],
      rules_applying: 0,
      records_on_hold: 0,
      people: [
        {
          ref: "user:a",
          kind: "user",
          principal_id: "a",
          name: "Alex Analyst",
          email: null,
          role: null,
          administrator: false,
          groups: {},
        },
        {
          ref: "user:b",
          kind: "user",
          principal_id: "b",
          name: "Avery Auditor",
          email: null,
          role: "Reviewer",
          administrator: false,
          groups: {},
        },
      ],
      warnings: [],
    });
    api.startWhoSeesWhat.mockImplementation(
      async (_c, request: { view: string }) => ({ job_id: request.view }),
    );
    await act(async () =>
      root.render(<WhoSeesWhat context={context} canDecide canCheck />),
    );
    await click("Check");
    const names = Array.from(
      host.querySelectorAll('[data-testid="person-name"]'),
    ).map((node) => node.textContent);
    expect(names).toEqual(["Alex Analyst", "Avery Auditor (Reviewer)"]);
  });

  it("opens the change waiting for approval without a click", async () => {
    const pending = {
      id: "c1",
      title: "Coaches see their own athletes",
      summary: "",
      status: "pending",
      created_at: "2026-11-01T00:00:00Z",
      finishing: false,
      applied_result: null,
      preview: null,
    };
    api.fetchChanges.mockResolvedValue({ change_sets: [pending] });
    api.fetchChange.mockResolvedValue(pending);
    await act(async () =>
      root.render(<WhoSeesWhat context={context} canDecide canCheck={false} />),
    );
    expect(host.textContent).not.toContain("Who sees what now");
    const row = host.querySelector<HTMLButtonElement>(
      '[data-testid="access-change-row"] button',
    )!;
    expect(row.textContent).toContain("Coaches see their own athletes");
    expect(api.fetchChange).toHaveBeenCalledWith(context, "c1");
    const review = () =>
      host.querySelector('[data-testid="access-change-review"]');
    expect(review()).not.toBeNull();
    await act(async () => row.click());
    expect(review()).toBeNull();
  });

  const base = {
    summary: "",
    created_at: "2026-11-01T00:00:00Z",
    finishing: false,
    applied_result: null,
    preview: null,
  };
  const titles = () =>
    Array.from(
      host.querySelectorAll('[data-testid="access-change-row"]'),
    ).map((row) => row.querySelector("button")!.textContent);

  it("puts what waits for approval first, then other work, then the history", async () => {
    const list = [
      { ...base, id: "c-applied", title: "Touchpoints rule", status: "applied" },
      { ...base, id: "c-pending", title: "Timeline rule", status: "pending" },
      { ...base, id: "c-reverted", title: "Old draft", status: "reverted" },
      { ...base, id: "c-rej-1", title: "Retry 1", status: "rejected" },
      { ...base, id: "c-rej-2", title: "Retry 2", status: "rejected" },
    ];
    api.fetchChanges.mockResolvedValue({ change_sets: list });
    api.fetchChange.mockResolvedValue(list[1]);
    const onPendingCountChange = vi.fn();
    await act(async () =>
      root.render(
        <WhoSeesWhat
          context={context}
          canDecide
          canCheck
          showLiveAccess={false}
          onPendingCountChange={onPendingCountChange}
        >
          <p>Hidden records here</p>
        </WhoSeesWhat>,
      ),
    );
    expect(host.textContent).not.toContain("Who sees what now");
    expect(onPendingCountChange).toHaveBeenCalledWith(1);
    expect(titles().map((title) => title?.replace(/(rule|draft).*/, "$1"))).toEqual([
      "Pending approvalTimeline rule",
      "AppliedTouchpoints rule",
      "RevertedOld draft",
    ]);
    const page = host.textContent!;
    expect(page.indexOf("Timeline rule")).toBeLessThan(
      page.indexOf("Hidden records here"),
    );
    expect(page.indexOf("Hidden records here")).toBeLessThan(
      page.indexOf("Touchpoints rule"),
    );
    await click("Show 2 rejected drafts");
    expect(titles()).toHaveLength(5);
  });

  it("keeps a change in place once it is decided", async () => {
    const pending = {
      ...base,
      id: "c1",
      title: "Timeline rule",
      status: "pending",
      preview: {
        status: "succeeded",
        processed: 1,
        total: 1,
        error: null,
        result: { people: [], rules: [], warnings: [], groups: [], inputs: [] },
      },
    };
    const applied = { ...pending, status: "applied", applying: [] };
    const older = { ...base, id: "c0", title: "Older rule", status: "applied" };
    api.fetchChanges.mockResolvedValueOnce({ change_sets: [older, pending] });
    api.fetchChanges.mockResolvedValue({ change_sets: [older, applied] });
    api.fetchChange.mockResolvedValue(pending);
    let answer: (change: unknown) => void = () => {};
    api.decideChange.mockImplementation(
      () => new Promise((resolve) => (answer = resolve)),
    );
    await act(async () =>
      root.render(
        <WhoSeesWhat
          context={context}
          canDecide
          canCheck={false}
          showLiveAccess={false}
        />,
      ),
    );
    await click("Approve");
    expect(
      host.querySelector('[data-testid="access-change-decision"]')?.textContent,
    ).toContain("Approving…");
    await act(async () => answer(applied));
    expect(titles()[0]).toContain("Timeline rule");
    expect(titles()[0]).toContain("Applied");
    expect(titles()[1]).toContain("Older rule");
    expect(
      host.querySelector('[data-testid="access-change-review"]'),
    ).not.toBeNull();
  });
});
