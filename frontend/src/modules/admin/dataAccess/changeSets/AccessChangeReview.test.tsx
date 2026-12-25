// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { AccessChange } from "./api";
import { AccessChangeReview } from "./AccessChangeReview";

const api = vi.hoisted(() => ({
  fetchChange: vi.fn(),
  decideChange: vi.fn(),
  revertChange: vi.fn(),
  explainPerson: vi.fn(),
  explainRecord: vi.fn(),
  startWhoSeesWhat: vi.fn(),
  fetchChanges: vi.fn(),
}));
vi.mock("./api", () => api);

const context = { projectId: "p1", tenantId: null };

function change(overrides: Partial<AccessChange> = {}): AccessChange {
  return {
    id: "c1",
    title: "Coaches see their own athletes",
    summary: "Limit athletes to the coach who manages them.",
    status: "pending",
    requested_via: "mcp",
    input_request_id: "r1",
    decided_at: null,
    decision_note: null,
    reverted_at: null,
    created_at: "2026-11-01T00:00:00Z",
    finishing: false,
    applied_result: null,
    preview: {
      job_id: "j1",
      status: "succeeded",
      processed: 3,
      total: 3,
      error: null,
      result: {
        groups: [
          {
            key: "entity:athlete",
            singular: "athlete",
            plural: "athletes",
            total: 3,
          },
        ],
        people: [
          {
            ref: "user:t",
            kind: "user",
            principal_id: "t",
            name: "Theo Harlan",
            email: null,
            role: "Coach",
            administrator: false,
            changed: true,
            groups: {
              "entity:athlete": {
                total: 3,
                before: 3,
                after: 1,
                gained: [],
                lost: ["a2", "a3"],
              },
            },
          },
          {
            ref: "user:o",
            kind: "user",
            principal_id: "o",
            name: "Owner",
            email: null,
            role: null,
            administrator: true,
            changed: false,
            groups: {
              "entity:athlete": {
                total: 3,
                before: 3,
                after: 3,
                gained: [],
                lost: [],
              },
            },
          },
        ],
        rules: [
          {
            id: "r",
            name: "Athletes by coach",
            change: "created",
            description:
              "athletes are restricted to the coach who manages them",
          },
          {
            id: "g",
            name: "Managers see their athletes",
            change: "inputs_approved",
            description: "managers get the teams of the athletes they manage",
          },
        ],
        inputs: [
          {
            rule: "g",
            name: "Managers see their athletes",
            message:
              "Approving also approves the records “Managers see their athletes” reads today, and the mapping “Roster” that links them. That covers every later sync of the mapping until someone changes it, so approve only if you trust everyone who edits its table.",
            sources: [
              {
                mapping_id: "m",
                name: "Roster",
                relationship_types: ["manages"],
              },
            ],
          },
        ],
        warnings: [
          {
            code: "loses_everything",
            message: "Vic will no longer see any athletes.",
            severity: "serious",
          },
        ],
        new_keys: 1,
      },
    },
    ...overrides,
  };
}

let host: HTMLDivElement;
let root: ReturnType<typeof createRoot>;

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
  Object.values(api).forEach((fn) => fn.mockReset());
});
afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
});

async function render(
  props: { canDecide?: boolean; onDecided?: (c: AccessChange) => void } = {},
) {
  await act(async () =>
    root.render(
      <AccessChangeReview
        context={context}
        changeId="c1"
        canDecide={props.canDecide ?? true}
        canCheck
        onDecided={props.onDecided}
      />,
    ),
  );
}

const button = (label: string) =>
  Array.from(host.querySelectorAll("button")).find(
    (item) => item.textContent === label,
  );

async function click(label: string) {
  const target = button(label);
  expect(target, label).toBeDefined();
  await act(async () => target!.click());
}

describe("AccessChangeReview", () => {
  it("shows the change in plain English with warnings and the people it changes", async () => {
    api.fetchChange.mockResolvedValue(change());
    await render();
    const text = host.textContent ?? "";
    const meters = [...host.querySelectorAll('[role="img"]')].map((meter) =>
      meter.getAttribute("aria-label"),
    );
    expect(meters).toContain(
      "Theo Harlan (Coach) will see 1 of 3 athletes, down from 3.",
    );
    expect(text).toContain("Loses 2");
    expect(text).toContain("Keeps 1");
    expect(text).toContain("Vic will no longer see any athletes.");
    expect(text).toContain(
      "athletes are restricted to the coach who manages them",
    );
    expect(text).toContain("New rule");
    expect(text).toContain("Starts counting what it reads");
    expect(text).toContain(
      "managers get the teams of the athletes they manage",
    );
    expect(text).toContain(
      "Approving also approves the records “Managers see their athletes” reads today, and the mapping “Roster” that links them. That covers every later sync of the mapping until someone changes it, so approve only if you trust everyone who edits its table.",
    );
    expect(text).not.toContain("Owner keeps seeing");
    await click("Show 1 person this does not change");
    expect(
      host.querySelector('[aria-label="Owner keeps seeing all 3 athletes."]'),
    ).not.toBeNull();
  });

  it("lists the keys that open a rule under its name instead of one long sentence", async () => {
    const base = change();
    const preview = base.preview!;
    const result = preview.result!;
    api.fetchChange.mockResolvedValue(
      change({
        preview: {
          ...preview,
          result: {
            ...result,
            rules: [
              {
                id: "r",
                name: "Contracts follow their athlete",
                change: "created",
                description: "the full sentence is not shown",
                outline: {
                  heading:
                    "Agreements open to people who hold any one of these in Athlete access:",
                  items: ["the linked athlete record", "'finance'"],
                },
              },
            ],
          },
        },
      }),
    );
    await render();
    const items = Array.from(host.querySelectorAll("li li")).map(
      (item) => item.textContent,
    );
    expect(items).toEqual(["the linked athlete record", "'finance'"]);
    const text = host.textContent ?? "";
    expect(text).toContain("Contracts follow their athleteNew rule");
    expect(text).toContain(
      "Agreements open to people who hold any one of these in Athlete access:",
    );
    expect(text).not.toContain("the full sentence is not shown");
  });

  it("approves in one click as the signed-in person and then offers confirmation and revert", async () => {
    api.fetchChange.mockResolvedValue(change());
    api.decideChange.mockResolvedValue(change({ status: "applied" }));
    const onDecided = vi.fn();
    await render({ onDecided });
    await click("Approve");
    expect(api.decideChange).toHaveBeenCalledWith(context, "c1", "approve");
    expect(onDecided).toHaveBeenCalledWith(
      expect.objectContaining({ status: "applied" }),
    );
    expect(host.textContent).toContain("Applied");
    expect(button("Confirm live access")).toBeDefined();
    await click("Revert");
    api.revertChange.mockResolvedValue(change({ status: "reverted" }));
    await click("Revert this change");
    expect(api.revertChange).toHaveBeenCalledWith(context, "c1");
    expect(host.textContent).toContain("Reverted");
  });

  it("shows the work an approval started with its progress", async () => {
    api.fetchChange.mockResolvedValue(
      change({
        status: "applied",
        applying: [
          {
            job_id: "w1",
            kind: "input_approve",
            status: "running",
            processed: 0,
            total: 5200,
            started_at: null,
            rule_name: "Managers see their athletes",
            source_kind: "existing",
            mapping_name: null,
          },
          {
            job_id: "w2",
            kind: "rule_apply",
            status: "succeeded",
            processed: 522,
            total: null,
            started_at: null,
            rule_name: "Athletes by coach",
            source_kind: null,
            mapping_name: null,
          },
        ],
      }),
    );
    await render();
    const progress = host.querySelector('[data-testid="approval-progress"]');
    expect(progress?.textContent).toContain(
      "Reviewing the records “Managers see their athletes” reads",
    );
    expect(progress?.textContent).toContain("0 of about 5,200 checked.");
    expect(progress?.textContent).toContain(
      "Applying “Athletes by coach” to every record and person",
    );
    expect(progress?.textContent).toContain("Done.");
    expect(progress?.textContent).not.toContain("Running");
  });

  it("drops the progress once every part is in place and keeps old warnings quiet", async () => {
    api.fetchChange.mockResolvedValue(
      change({
        status: "applied",
        summary:
          "Close every kind no rule covers.\nAlready governed and unchanged: agreement, invoice.",
        applying: [
          {
            job_id: "w2",
            kind: "rule_apply",
            status: "succeeded",
            processed: 522,
            total: null,
            started_at: null,
            rule_name: "Athletes by coach",
            source_kind: null,
            mapping_name: null,
          },
        ],
      }),
    );
    await render();
    expect(host.querySelector('[data-testid="approval-progress"]')).toBeNull();
    const label = Array.from(host.querySelectorAll("span.font-medium")).find(
      (item) => item.textContent === "Already governed and unchanged:",
    );
    expect(label?.parentElement?.textContent).toBe(
      "Already governed and unchanged: agreement, invoice.",
    );
    expect(host.textContent).toContain("Shown when this change was reviewed:");
    expect(host.querySelector(".text-destructive")).toBeNull();
    expect(host.textContent).toContain("Approving also approved");
  });

  it("sets apart a long label but never a sentence that reaches a colon", async () => {
    const label =
      "Kept open to every member because the Acme app and the access grants read them";
    api.fetchChange.mockResolvedValue(
      change({
        summary: `${label}: access_tier, alert_rule.\nSets up the tiers. Each vertical gets a key: its lead sees its athletes.`,
      }),
    );
    await render();
    const labels = Array.from(host.querySelectorAll("span.font-medium")).map(
      (item) => item.textContent,
    );
    expect(labels).toContain(`${label}:`);
    expect(labels.some((text) => text?.startsWith("Sets up the tiers"))).toBe(
      false,
    );
    expect(host.textContent).toContain(
      "Sets up the tiers. Each vertical gets a key: its lead sees its athletes.",
    );
  });

  it("leaves out what approval would have covered once a change is rejected", async () => {
    api.fetchChange.mockResolvedValue(change({ status: "rejected" }));
    await render();
    expect(host.textContent).not.toContain("Approving also");
  });

  it("marks only the warnings where someone loses access as serious", async () => {
    const base = change();
    const result = base.preview!.result!;
    api.fetchChange.mockResolvedValue(
      change({
        preview: {
          ...base.preview!,
          result: {
            ...result,
            warnings: [
              ...result.warnings,
              {
                code: "rule_matches_nothing",
                message: "The rule matches no records.",
                severity: "review",
              },
            ],
          },
        },
      }),
    );
    await render();
    const serious = Array.from(
      host.querySelectorAll("li.text-destructive"),
    ).map((item) => item.textContent);
    expect(serious).toEqual(["Vic will no longer see any athletes."]);
    expect(host.textContent).toContain("The rule matches no records.");
  });

  it("rejects without applying anything", async () => {
    api.fetchChange.mockResolvedValue(change());
    api.decideChange.mockResolvedValue(change({ status: "rejected" }));
    await render();
    await click("Reject");
    expect(api.decideChange).toHaveBeenCalledWith(context, "c1", "reject");
    expect(host.textContent).toContain("Rejected");
    expect(button("Approve")).toBeUndefined();
  });

  it("holds approval until the preview is ready", async () => {
    api.fetchChange.mockResolvedValue(
      change({
        preview: {
          job_id: "j",
          status: "running",
          processed: 1,
          total: 3,
          error: null,
          result: null,
        },
      }),
    );
    await render();
    expect(host.textContent).toContain(
      "Working out who will see what after this change.",
    );
    expect(button("Approve")!.disabled).toBe(true);
  });

  it("tells a person without authority that they cannot approve", async () => {
    api.fetchChange.mockResolvedValue(change());
    await render({ canDecide: false });
    expect(button("Approve")).toBeUndefined();
    expect(host.textContent).toContain(
      "Only someone who can change access rules can approve this.",
    );
  });

  it("spot checks a person's records and a record's people with reasons", async () => {
    api.fetchChange.mockResolvedValue(change());
    api.explainPerson.mockResolvedValue({
      person: { ref: "user:t", name: "Theo Harlan", role: "Coach" },
      total: 1,
      records: [
        {
          id: "a2",
          name: "Jo Park",
          group: "entity:athlete",
          can_open: false,
          change: "loses",
          reason: "nothing they hold opens this athlete",
        },
      ],
    });
    api.explainRecord.mockResolvedValue({
      record: { id: "a2", name: "Jo Park", group: "entity:athlete" },
      people: [
        {
          ref: "user:o",
          name: "Owner",
          role: null,
          can_open: true,
          change: null,
          reason: "they are an administrator",
        },
      ],
    });
    await render();
    await click("Check their records");
    expect(api.explainPerson).toHaveBeenCalledWith(context, "c1", {
      kind: "user",
      principal_id: "t",
    });
    expect(host.textContent).toContain(
      "Cannot open it because nothing they hold opens this athlete.",
    );
    expect(host.textContent).toContain("Loses");
    await click("Jo Park");
    expect(api.explainRecord).toHaveBeenCalledWith(context, "c1", "a2");
    expect(host.textContent).toContain(
      "Who can open Jo Park after this change",
    );
    expect(host.textContent).toContain(
      "Can open it because they are an administrator.",
    );
  });

  it("reports keys revert had to keep", async () => {
    api.fetchChange.mockResolvedValue(
      change({
        status: "reverted",
        applied_result: {
          cleanup_left: [
            {
              op: "delete_key",
              id: "k",
              message:
                "“everyone” was kept because past record access mentions it. It gives no one access.",
            },
          ],
        },
      }),
    );
    await render();
    expect(host.textContent).toContain("It gives no one access.");
  });
});
