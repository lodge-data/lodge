// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { AccessContext } from "@/modules/admin/dataAccess/api";
import type { CheckState, PersonaHolds } from "./checksApi";
import { PersonaChecks } from "./PersonaChecks";

const api = vi.hoisted(() => ({
  readChecks: vi.fn(),
  runChecks: vi.fn(),
  acceptDrift: vi.fn(),
  saveExpectations: vi.fn(),
}));
vi.mock("./checksApi", () => api);

const context = { projectId: "project-1", tenantId: null } as AccessContext;
const TABLE = "aaaaaaaa-0000-4000-8000-000000000001";
const ORG = "aaaaaaaa-0000-4000-8000-000000000002";
const SYNC_CAUSE = {
  id: "link_removed|2026-12-15T04:41:18+00:00|corin,adrian|manages|||42|",
  kind: "link_removed" as const,
  at: "2026-12-15T04:41:18+00:00",
  by: "Sync of Acme athletes - master",
  text: "Removed the link Adrian manages Corin Walden (row 42)",
  source: {
    table_id: "a0000001-0000-0000-0000-000000000000",
    table_name: "Acme athletes - master",
    mapping_name: "Athlete record (Acme athletes - master)",
    run_id: "a0000002-0000-0000-0000-000000000000",
    row_key: "42",
  },
  rule: null,
  group: "link_removed|a0000002|a0000003",
};
const explained = (holds: PersonaHolds = { held: [], lines: [] }) => ({
  requires: [
    {
      dimension: "Athlete record",
      any_of: [
        { kind: "relation" as const, text: "People who manage Corin Walden" },
        {
          kind: "role" as const,
          text: "Editor, Front Desk or Viewer role",
        },
      ],
    },
  ],
  holds,
  cause: SYNC_CAUSE,
  checked_since: "2026-12-14T20:47:00+00:00",
  recorded_from: null,
});
const lostTable = (id: string, persona: string) => ({
  persona_id: id,
  persona,
  group: "datatable:*",
  gained: [],
  lost: [TABLE],
  reasons: { [TABLE]: "nothing they hold opens this data table" },
  explanations: { [TABLE]: explained() },
});

const state: CheckState = {
  status: "failing",
  checked_at: "2026-11-20T04:13:46+00:00",
  trigger: "access_changed",
  fingerprint: "f".repeat(64),
  confirm_after_seconds: 300,
  pending: null,
  result: {
    groups: [
      {
        key: "datatable:*",
        singular: "data table",
        plural: "data tables",
      },
      {
        key: "entity:organization",
        singular: "organization",
        plural: "organizations",
      },
    ],
    personas: [],
    records_on_hold: 0,
    violations: [],
    drift: [
      lostTable("p1", "Alma Brenwick (Admin)"),
      lostTable("p2", "Marj Pellor (Admin)"),
      lostTable("p3", "Desmond Boyle (Executive)"),
      {
        persona_id: "p4",
        persona: "Arlo Vance (Section lead)",
        group: "entity:organization",
        gained: [ORG],
        lost: [],
        reasons: { [ORG]: "Arlo Vance leads this organization" },
      },
    ],
    confirming: {
      violations: [],
      drift: [
        {
          ...lostTable("p5", "Jessa Norwood (Admin)"),
          first_seen: "2026-11-20T04:13:46+00:00",
        },
      ],
    },
    explained: [],
    names: { [TABLE]: "Acme Outreach Group - people", [ORG]: "Paylark INC" },
  },
};

let root: Root;
let container: HTMLDivElement;

beforeEach(() => {
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  api.readChecks.mockResolvedValue(state);
  api.acceptDrift.mockResolvedValue(state);
});

afterEach(() => {
  act(() => root.unmount());
  container.remove();
  vi.clearAllMocks();
});

async function render() {
  await act(async () => {
    root.render(
      <MemoryRouter>
        <PersonaChecks context={context} editable />
      </MemoryRouter>,
    );
  });
  await act(async () => {});
}

const section = (title: string) =>
  [...container.querySelectorAll("section, div")].find((node) =>
    node.querySelector("h2, h3")?.textContent?.includes(title),
  ) as HTMLElement;

describe("PersonaChecks", () => {
  it("names the change that moved a record, with what opens it and what each persona has", async () => {
    await render();
    const unapproved = section("Changes nobody approved");
    const text = unapproved.textContent ?? "";
    const personas = unapproved.querySelector('ul[aria-label="Personas"]');
    expect(
      [...(personas?.querySelectorAll("li") ?? [])].map(
        (chip) => chip.textContent,
      ),
    ).toEqual([
      "ABAlma BrenwickAdmin",
      "MPMarj PellorAdmin",
      "DBDesmond BoyleExecutive",
    ]);
    expect(text).toContain("lost 1 data table");
    expect(text).toContain(
      "Removed the link Adrian manages Corin Walden (row 42)",
    );
    expect(text).toContain("Sync of Acme athletes - master");
    const source = [...unapproved.querySelectorAll("a")].find((link) =>
      link.textContent?.includes("Open Acme athletes - master, row 42"),
    );
    expect(source?.getAttribute("href")).toContain(
      "/projects/project-1/tables/a0000001-0000-0000-0000-000000000000",
    );
    expect(text).toContain("Acme Outreach Group - people");
    expect(text).toContain("To open it");
    expect(text).toContain("People who manage Corin Walden");
    // Each way to open it is its own line, never one long "or" sentence.
    const options = [...unapproved.querySelectorAll("h4")]
      .find((heading) => heading.textContent === "To open it")!
      .parentElement!.querySelectorAll("li");
    expect([...options].map((option) => option.textContent)).toEqual([
      "People who manage Corin Walden",
      "Editor, Front Desk or Viewer role",
    ]);
    expect(options[1].querySelector("svg")).not.toBeNull();
    expect(text).toContain("Alma Brenwick");
    expect(text).not.toContain("No current access rule");
    expect(text).not.toContain("couldn");
    expect(text).not.toContain("Record created");
    expect(text).not.toContain(TABLE);
  });

  it("says what the persona manages, then the gap, and names a same-name duplicate once with a link", async () => {
    api.readChecks.mockResolvedValue({
      ...state,
      result: {
        ...state.result!,
        drift: [
          {
            ...lostTable("p1", "Adrian (Manager)"),
            explanations: {
              [TABLE]: explained({
                held: [
                  {
                    verb: "manages",
                    names: ["Bastian Crewe", "Tamsin Marsh", "Zeno Harker"],
                    more: 2,
                  },
                ],
                lines: [
                  {
                    kind: "miss",
                    text: "Doesn't manage Corin Walden",
                    record_id: null,
                  },
                  {
                    kind: "duplicate",
                    text: 'Manages a different "Corin Walden" record (possible duplicate)',
                    record_id: "dup-record",
                  },
                ],
              }),
            },
          },
        ],
        confirming: { violations: [], drift: [] },
      },
    });
    await render();
    const unapproved = section("Changes nobody approved");
    const text = unapproved.textContent ?? "";
    expect(text).toContain(
      "Manages: Bastian Crewe, Tamsin Marsh, Zeno Harker, +2 more",
    );
    expect(text).toContain("Doesn't manage Corin Walden");
    expect(text).toContain(
      'Manages a different "Corin Walden" record (possible duplicate)',
    );
    const open = [...unapproved.querySelectorAll("a")].find(
      (link) => link.textContent === "Open that record",
    );
    expect(open?.getAttribute("href")).toContain("dup-record");
  });

  it("still shows what opens a record from a check stored before options had kinds", async () => {
    api.readChecks.mockResolvedValue({
      ...state,
      result: {
        ...state.result!,
        drift: [
          {
            ...lostTable("p1", "Adrian (Manager)"),
            explanations: {
              [TABLE]: {
                ...explained(),
                requires: [
                  {
                    dimension: "Athlete access",
                    any_of: ["People with the Editor or Viewer roles"],
                  },
                ],
              },
            },
          },
        ],
        confirming: { violations: [], drift: [] },
      },
    });
    await render();
    const unapproved = section("Changes nobody approved");
    const options = [...unapproved.querySelectorAll("h4")]
      .find((heading) => heading.textContent === "To open it")!
      .parentElement!.querySelectorAll("li");
    expect([...options].map((option) => option.textContent)).toEqual([
      "People with the Editor or Viewer roles",
    ]);
    expect(options[0].querySelector("svg")).not.toBeNull();
  });

  it("says once what several identical requirements ask for and what the persona has", async () => {
    const once = explained({
      held: [
        { verb: "manages", names: [], more: 0 },
        { verb: "holds", names: ["everyone", "finance"], more: 0 },
      ],
      lines: [{ kind: "opens", text: "Has one of these", record_id: null }],
    });
    const other = {
      dimension: "Region",
      any_of: [
        { kind: "role" as const, text: "Regional role" },
        once.requires[0].any_of[0],
      ],
    };
    api.readChecks.mockResolvedValue({
      ...state,
      result: {
        ...state.result!,
        drift: [
          {
            ...lostTable("p1", "Adrian (Manager)"),
            explanations: {
              [TABLE]: {
                ...once,
                requires: [...once.requires, other, ...once.requires],
                holds: {
                  held: [...once.holds.held, ...once.holds.held],
                  lines: [...once.holds.lines, ...once.holds.lines],
                },
              },
            },
          },
        ],
        confirming: { violations: [], drift: [] },
      },
    });
    await render();
    const unapproved = section("Changes nobody approved");
    const column = (title: string) =>
      [...unapproved.querySelectorAll("h4")].find(
        (heading) => heading.textContent === title,
      )!.parentElement!;
    // A requirement that differs keeps all its options, shared ones included.
    expect(
      [...column("To open it").querySelectorAll("li")].map(
        (option) => option.textContent,
      ),
    ).toEqual([
      "People who manage Corin Walden",
      "Editor, Front Desk or Viewer role",
      "Regional role",
      "People who manage Corin Walden",
    ]);
    expect(
      [...column("Adrian").querySelectorAll("p, li")].map(
        (line) => line.textContent,
      ),
    ).toEqual([
      "Manages: nothing",
      "Holds: everyone, finance",
      "Has one of these",
    ]);
  });

  it("says a persona who holds nothing in the dimension manages nothing", async () => {
    api.readChecks.mockResolvedValue({
      ...state,
      result: {
        ...state.result!,
        drift: [
          {
            ...lostTable("p1", "Adrian (Manager)"),
            explanations: {
              [TABLE]: explained({
                held: [{ verb: "manages", names: [], more: 0 }],
                lines: [],
              }),
            },
          },
        ],
        confirming: { violations: [], drift: [] },
      },
    });
    await render();
    expect(section("Changes nobody approved").textContent).toContain(
      "Manages: nothing",
    );
  });

  it("says plainly when a check predates recorded causes, keeping its reason", async () => {
    await render();
    const text = section("Changes nobody approved").textContent ?? "";
    expect(text).toContain("gained 1 organization");
    expect(text).toContain("Paylark INC");
    expect(text).toContain("This check ran before Lodge recorded causes.");
    expect(text).toContain(
      "Arlo Vance: Can open it because Arlo Vance leads this organization.",
    );
  });

  it("shows a kind of change newer than this page instead of crashing", async () => {
    const newer = (id: string, text: string) => ({
      ...explained(),
      cause: { ...SYNC_CAUSE, id, kind: "added_later" as never, text },
    });
    const drift = (ids: string[]) => [
      {
        ...lostTable("p1", "Alma Brenwick (Admin)"),
        lost: ids,
        explanations: Object.fromEntries(
          ids.map((id, index) => [id, newer(`c${index}`, `New change ${index}`)]),
        ),
      },
    ];
    const show = async (ids: string[]) => {
      api.readChecks.mockResolvedValue({
        ...state,
        result: { ...state.result!, drift: drift(ids) },
      });
      await render();
      return container.textContent ?? "";
    };
    expect(await show([TABLE])).toContain("New change 0");
    act(() => root.unmount());
    root = createRoot(container);
    const several = await show([TABLE, ORG]);
    expect(several).toContain("Made 2 changes");
    expect(several).not.toContain("Edited access rules");
  });

  it("accepts one change on its own", async () => {
    await render();
    const unapproved = section("Changes nobody approved");
    const accepts = [...unapproved.querySelectorAll("button")].filter(
      (button) => button.textContent === "Accept",
    );
    expect(accepts).toHaveLength(2);
    await act(async () => accepts[0].click());
    expect(api.acceptDrift).toHaveBeenCalledWith(context, "f".repeat(64), [
      { persona_id: "p1", group: "datatable:*" },
      { persona_id: "p2", group: "datatable:*" },
      { persona_id: "p3", group: "datatable:*" },
    ]);
  });

  it("shows what is being confirmed apart from what fails, without accepting it", async () => {
    await render();
    expect(container.textContent).toContain("1 change being confirmed");
    const held = section("Being confirmed");
    expect(held.textContent).toContain("5 minutes");
    expect(held.textContent).toContain("lost 1 data table");
    expect(
      [...held.querySelectorAll("button")].some(
        (button) => button.textContent === "Accept",
      ),
    ).toBe(false);
  });

  it("says where it looked when nothing recorded explains a move, and since when Lodge kept evidence", async () => {
    api.readChecks.mockResolvedValue({
      ...state,
      result: {
        ...state.result!,
        drift: [
          {
            ...lostTable("p1", "Adrian (Manager)"),
            explanations: {
              [TABLE]: {
                ...explained(),
                cause: null,
                recorded_from: "2026-12-16T21:00:00+00:00",
              },
            },
          },
        ],
        confirming: { violations: [], drift: [] },
      },
    });
    await render();
    const text = section("Changes nobody approved").textContent ?? "";
    expect(text).toContain(
      "Lodge could not find what caused this. It began keeping these changes on",
    );
    expect(text).toContain(
      "Check that the access is right before you accept it.",
    );
  });

  it("groups records by cause and keeps the panel one size whichever record is shown", async () => {
    const SECOND = "a0000117-0000-4000-8000-000000000117";
    const both = {
      ...lostTable("p1", "Adrian (Manager)"),
      lost: [TABLE, SECOND],
      explanations: {
        [TABLE]: explained(),
        [SECOND]: {
          ...explained(),
          requires: [
            {
              dimension: "Athlete record",
              any_of: [
                {
                  kind: "relation" as const,
                  text: "People who manage Tycho Frost",
                },
              ],
            },
          ],
        },
      },
    };
    api.readChecks.mockResolvedValue({
      ...state,
      result: {
        ...state.result!,
        drift: [both],
        names: { ...state.result!.names, [SECOND]: "Tycho Frost" },
        confirming: { violations: [], drift: [] },
      },
    });
    await render();
    const unapproved = section("Changes nobody approved");
    expect(
      unapproved.textContent?.match(/Removed the link Adrian manages/g),
    ).toHaveLength(1);
    const list = unapproved.querySelector('ul[aria-label="Records"]');
    const panel = list?.parentElement as HTMLElement;
    const sized = panel.className;
    expect(sized).toContain("h-[22rem]");
    expect(unapproved.textContent).toContain("People who manage Tycho Frost");
    const other = [...(list?.querySelectorAll("button") ?? [])].find(
      (button) => button.textContent === "Acme Outreach Group - people",
    );
    await act(async () => other?.click());
    expect(unapproved.textContent).toContain("People who manage Corin Walden");
    expect(unapproved.textContent).not.toContain(
      "People who manage Tycho Frost",
    );
    expect(unapproved.textContent).not.toContain("2 data tables lost");
    expect(panel.className).toBe(sized);
  });

  it("summarizes a run that removed a different link per row, and names each record's own", async () => {
    const SECOND = "a0000117-0000-4000-8000-000000000117";
    const row = (text: string, row_key: string) => ({
      ...explained(),
      cause: {
        ...SYNC_CAUSE,
        id: `link_removed|${row_key}`,
        text,
        source: { ...SYNC_CAUSE.source, row_key },
      },
    });
    api.readChecks.mockResolvedValue({
      ...state,
      result: {
        ...state.result!,
        drift: [
          {
            ...lostTable("p1", "Adrian (Manager)"),
            lost: [TABLE, SECOND],
            explanations: {
              [TABLE]: row(
                "Removed the link Adrian manages Corin Walden (row 9)",
                "9",
              ),
              [SECOND]: row(
                "Removed the link Adrian manages Tycho Frost (row 33)",
                "33",
              ),
            },
          },
        ],
        names: { ...state.result!.names, [SECOND]: "Tycho Frost" },
        confirming: { violations: [], drift: [] },
      },
    });
    await render();
    const unapproved = section("Changes nobody approved");
    const text = unapproved.textContent ?? "";
    expect(text).toContain("Removed 2 links");
    expect(text).toContain("Open Acme athletes - master");
    expect(text).toContain(
      "Removed the link Adrian manages Tycho Frost (row 33)",
    );
    expect(text).toContain("Open Acme athletes - master, row 33");
    expect(text).not.toContain("Corin Walden (row 9)");

    // The narrow layout picks the record above its detail.
    const picker = unapproved.querySelector("select") as HTMLSelectElement;
    expect([...picker.options].map((option) => option.textContent)).toEqual(
      expect.arrayContaining(["Tycho Frost"]),
    );
    const other = [...picker.options].find(
      (option) => option.value !== picker.value,
    )!;
    await act(async () => {
      const setValue = Object.getOwnPropertyDescriptor(
        HTMLSelectElement.prototype,
        "value",
      )!.set!;
      setValue.call(picker, other.value);
      picker.dispatchEvent(new Event("change", { bubbles: true }));
    });
    expect(unapproved.textContent).toContain("Corin Walden (row 9)");
  });

  it("keeps screen-reader count labels inside positioned cells so they cannot expand document scroll", async () => {
    api.readChecks.mockResolvedValue({
      ...state,
      result: {
        ...state.result!,
        personas: [
          {
            id: "p1",
            name: "Lena Morrow (Section lead)",
            opens_project: true,
            expectations: [],
            groups: {
              "datatable:*": { count: 113, total: 500 },
              "entity:organization": { count: 487, total: 500 },
            },
          },
        ],
      },
    });
    await render();
    const scroller = container.firstElementChild as HTMLElement;
    expect(scroller.className).toContain("relative");
    const srOnlyNodes = [...container.querySelectorAll("table .sr-only")];
    expect(srOnlyNodes.length).toBeGreaterThan(0);
    for (const node of srOnlyNodes) {
      expect(node.parentElement?.className).toContain("relative");
    }
  });

  it("lists what confirmed data moved without asking anyone to accept it", async () => {
    api.readChecks.mockResolvedValue({
      ...state,
      status: "passing",
      result: {
        ...state.result!,
        drift: [],
        confirming: { violations: [], drift: [] },
        routine: [
          {
            persona_id: "p1",
            persona: "Theo",
            group: "entity:organization",
            gained: 3,
            lost: 0,
            at: "2026-12-20T10:00:00+00:00",
            sources: ["Shared contacts"],
          },
        ],
      },
    });
    await render();
    const listed = section("Kept up to date by confirmed data");
    expect(listed.textContent).toContain(
      "3 more organizations, from Shared contacts",
    );
    expect(listed.querySelector("button")).toBeNull();
    expect(container.textContent).not.toContain("Changes nobody approved");
  });
});
