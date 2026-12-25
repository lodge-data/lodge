// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { AccessContext } from "@/modules/admin/dataAccess/api";
import type { CheckState } from "./checksApi";
import { PersonaChecks } from "./PersonaChecks";
import { PERSONA_CHECK_CHANGED_EVENT } from "./unapprovedChanges";

const api = vi.hoisted(() => ({
  readChecks: vi.fn(),
  runChecks: vi.fn(),
  acceptDrift: vi.fn(),
  saveExpectations: vi.fn(),
}));
vi.mock("./checksApi", () => api);

const context = { projectId: "project-1", tenantId: null } as AccessContext;
const SUMMARY = "a0000103-0000-4000-9000-000000000103";
const HIDDEN = "a0000134-0000-4000-8000-000000000134";
const BARE = "a0000118-0000-4000-9000-000000000118";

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
        key: "entity:touchpoint_summary",
        singular: "touchpoint summary",
        plural: "touchpoint summaries",
      },
    ],
    personas: [],
    records_on_hold: 0,
    violations: [],
    drift: [
      {
        persona_id: "p1",
        persona: "Arlo Vance (Section lead)",
        group: "entity:touchpoint_summary",
        gained: [SUMMARY, HIDDEN, BARE],
        lost: [],
      },
    ],
    explained: [],
    names: {
      [SUMMARY]: "Touchpoint summary",
      [HIDDEN]: "Touchpoint summary",
      [BARE]: "Touchpoint summary",
    },
  },
  records: {
    [SUMMARY]: {
      kind: "entity",
      readable: true,
      name: "Touchpoint summary",
      properties: {
        subject: "Spring renewal call",
        touchpoint_date: "2026-11-17",
      },
      linked: ["Paylark INC", "Arlo Vance"],
      linked_total: 4,
    },
    [HIDDEN]: { kind: "entity", readable: false },
    [BARE]: {
      kind: "entity",
      readable: true,
      name: "",
      properties: {},
      linked: [],
    },
  },
};

let root: Root;
let container: HTMLDivElement;

beforeEach(() => {
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  api.readChecks.mockResolvedValue(state);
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

const options = () =>
  [
    ...container.querySelectorAll('ul[aria-label="Records"] button'),
  ] as HTMLButtonElement[];
const panel = () =>
  container.querySelector('ul[aria-label="Records"]')!
    .nextElementSibling as HTMLElement;

async function show(title: string) {
  const option = options().find((button) => button.textContent === title);
  expect(option).toBeDefined();
  await act(async () => option!.click());
}

describe("persona check records", () => {
  it("names a record by its own facts and links it, never by its type alone", async () => {
    await render();
    await show("Spring renewal call");
    const link = [...panel().querySelectorAll("a")].find(
      (anchor) => anchor.textContent === "Spring renewal call",
    );
    expect(link?.getAttribute("href")).toContain(SUMMARY);
    expect(link?.getAttribute("href")).toContain("project-1");
    expect(panel().textContent).toContain(
      "Touchpoint summary · Touchpoint date:",
    );
    expect(panel().textContent).toContain(
      "Linked to Paylark INC, Arlo Vance and 2 more",
    );
    expect(panel().textContent).toContain("Open record");
  });

  it("gives a record the reader cannot open no link and says why its details are hidden", async () => {
    await render();
    await show("A record you cannot open");
    expect(panel().textContent).toContain("You cannot open this record");
    expect(panel().querySelector("a")).toBeNull();
  });

  it("never shows the bare type label as a record's name", async () => {
    await render();
    const names = options().map((button) => button.textContent);
    expect(names).toHaveLength(3);
    expect(names).not.toContain("Touchpoint summary");
  });

  it("tells the badges when an accept moves the check, not on the first read", async () => {
    const heard = vi.fn();
    window.addEventListener(PERSONA_CHECK_CHANGED_EVENT, heard);
    await render();
    expect(heard).not.toHaveBeenCalled();

    api.acceptDrift.mockResolvedValue({});
    api.readChecks.mockResolvedValue({
      ...state,
      status: "passing",
      fingerprint: "e".repeat(64),
      result: { ...state.result, drift: [] },
    });
    const accept = [...container.querySelectorAll("button")].find(
      (button) => button.textContent === "Accept all changes",
    );
    await act(async () => accept!.click());
    await act(async () => {});
    window.removeEventListener(PERSONA_CHECK_CHANGED_EVENT, heard);
    expect(api.acceptDrift).toHaveBeenCalled();
    expect(heard).toHaveBeenCalledTimes(1);
  });
});
