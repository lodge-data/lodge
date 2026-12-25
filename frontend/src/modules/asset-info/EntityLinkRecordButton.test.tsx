// @vitest-environment jsdom
import { act, type ReactNode } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { ApiRequestError } from "@/api/client";
import { EntityLinkRecordButton } from "./EntityLinkRecordButton";

const HOME = "11111111-1111-4111-8111-111111111111";
const TEAM_DATA = "22222222-2222-4222-8222-222222222222";
const HIDDEN = "33333333-3333-4333-8333-333333333333";
const TENANT = "00000000-0000-4000-8000-000000000001";

const api = vi.hoisted(() => ({
  calls: [] as Array<{ path: string; init?: RequestInit }>,
  postError: null as unknown,
}));
vi.mock("@/api/client", async (original) => ({
  ...(await original<typeof import("@/api/client")>()),
  apiFetch: async (path: string, init?: RequestInit) => {
    api.calls.push({ path, init });
    return respond(path, init);
  },
}));
vi.mock("@/lib/toastBus", () => ({
  showSuccessToast: vi.fn(),
  showErrorToast: vi.fn(),
}));
vi.mock("@/components/workbench/ConfigurationWalkthrough", () => ({
  ConfigurationWalkthrough: (p: {
    open: boolean;
    title: ReactNode;
    children: ReactNode;
    step: number;
    steps: readonly string[];
    busy: boolean;
    canContinue: boolean;
    error?: string | null;
    onContinue: () => void;
    onSubmit: () => void;
  }) =>
    p.open ? (
      <section>
        <h1>{p.title}</h1>
        {p.children}
        {p.error ? <p data-testid="walkthrough-error">{p.error}</p> : null}
        {p.step < p.steps.length - 1 ? (
          <button disabled={!p.canContinue} onClick={p.onContinue}>
            Next
          </button>
        ) : (
          <button disabled={p.busy || !p.canContinue} onClick={p.onSubmit}>
            Save
          </button>
        )}
      </section>
    ) : null,
}));

function linkType(name: string, from: string, to: string, toProject: string | null) {
  return {
    id: name,
    name,
    display_name: name === "note_covers_game" ? "Covers game" : name,
    description: null,
    from_entity_type: from,
    to_entity_type: to,
    from_type_project_id: null,
    to_type_project_id: toProject,
    cardinality: "many_to_many",
    properties: [],
    predicate_aliases: null,
    inference_enabled: false,
    inference_policy: null,
    deprecated_at: null,
    created_at: "2026-11-01T00:00:00Z",
    updated_at: "2026-11-01T00:00:00Z",
  };
}

function respond(path: string, init?: RequestInit): unknown {
  const url = new URL(path, "http://lodge.test");
  if (url.pathname === "/projects") {
    return [
      { id: HOME, name: "Scoreboard Cards", tenant_id: TENANT, effective_capabilities: ["ontology.data.read"] },
      { id: TEAM_DATA, name: "AcmeStats", tenant_id: TENANT, effective_capabilities: ["ontology.data.read"] },
      { id: HIDDEN, name: "Finance", tenant_id: TENANT, effective_capabilities: [] },
    ];
  }
  if (url.pathname === "/admin/relationship-types") {
    return [
      linkType("note_covers_game", "game_note", "game", TEAM_DATA),
      linkType("note_cites_ledger", "game_note", "ledger", HIDDEN),
    ];
  }
  if (url.pathname === "/admin/entity-types") {
    return url.searchParams.get("project_id") === TEAM_DATA
      ? [
          { name: "game", parent_type: null },
          { name: "bowl_game", parent_type: "game" },
        ]
      : [{ name: "game_note", parent_type: null }];
  }
  if (url.pathname === "/network/search") {
    return {
      results: [
        { id: "note-1", canonical_name: "Week 9 note", entity_type: "game_note", mention_count: 1 },
        { id: "game-7", canonical_name: "Ohio State at Wisconsin", entity_type: "game", mention_count: 3 },
      ],
      total: 2,
      has_more: false,
      next_offset: null,
    };
  }
  if (url.pathname === "/ontology/relationships" && init?.method === "POST") {
    if (api.postError) throw api.postError;
    return { id: "rel-1" };
  }
  throw new Error(`unexpected request ${path}`);
}

Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
let host: HTMLDivElement;
let root: Root;
const linked = vi.fn();

beforeEach(() => {
  api.calls = [];
  api.postError = null;
  linked.mockReset();
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
});

afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
});

async function settle(ms = 0) {
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, ms));
  });
}

function button(text: string): HTMLButtonElement {
  const found = Array.from(host.querySelectorAll("button")).find((node) =>
    node.textContent?.includes(text),
  );
  if (!found) throw new Error(`no button "${text}"`);
  return found;
}

async function click(node: HTMLElement) {
  await act(async () => node.click());
  await settle();
}

async function type(input: HTMLInputElement, value: string) {
  const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!;
  await act(async () => {
    setter.call(input, value);
    input.dispatchEvent(new Event("input", { bubbles: true }));
  });
  await settle(250);
}

async function openAndPickGame() {
  await act(async () =>
    root.render(
      <EntityLinkRecordButton
        projectId={HOME}
        recordId="note-1"
        recordName="Week 9 note"
        recordType="game_note"
        onLinked={linked}
      />,
    ),
  );
  await click(button("Link to record"));
  await settle();
  await click(button("Covers game"));
  await click(button("Next"));
  const search = host.querySelector<HTMLInputElement>('input[aria-label^="Search records in"]')!;
  await type(search, "Ohio");
  // The record being linked is never offered as its own partner.
  const offered = Array.from(host.querySelectorAll('[role="option"]')).map((n) => n.textContent);
  expect(offered).toEqual(["Ohio State at Wisconsingame"]);
  await click(button("Ohio State at Wisconsin"));
  await click(button("Next"));
}

it("offers link kinds for this record and blocks a project the person cannot read", async () => {
  await act(async () =>
    root.render(
      <EntityLinkRecordButton
        projectId={HOME}
        recordId="note-1"
        recordName="Week 9 note"
        recordType="game_note"
        onLinked={linked}
      />,
    ),
  );
  await click(button("Link to record"));
  await settle();
  expect(host.textContent).toContain("This record links to a game in AcmeStats.");
  const blocked = button("note_cites_ledger");
  expect(blocked.disabled).toBe(true);
  expect(blocked.textContent).toContain("You cannot read records in that project.");
  expect(button("Next").disabled).toBe(true);
});

it("searches the other side's project for its kinds and saves the link", async () => {
  await openAndPickGame();

  const search = api.calls.find((call) => call.path.startsWith("/network/search"))!;
  const params = new URL(search.path, "http://lodge.test").searchParams;
  expect(params.get("project_id")).toBe(TEAM_DATA);
  expect(params.get("q")).toBe("Ohio");
  expect(params.getAll("entity_type")).toEqual(["bowl_game", "game"]);
  expect(params.get("include_all")).toBe("true");

  expect(host.textContent).toContain("game in AcmeStats");
  await click(button("Save"));
  const post = api.calls.find((call) => call.init?.method === "POST")!;
  expect(JSON.parse(String(post.init?.body))).toEqual({
    project_id: HOME,
    relationship_type: "note_covers_game",
    from_entity_id: "note-1",
    to_entity_id: "game-7",
  });
  expect(linked).toHaveBeenCalledTimes(1);
  expect(host.querySelector("section")).toBeNull();
});

it("keeps the walkthrough open with plain copy when the save is refused", async () => {
  api.postError = new ApiRequestError({ status: 403, message: "Forbidden" });
  await openAndPickGame();
  await click(button("Save"));
  expect(host.querySelector('[data-testid="walkthrough-error"]')?.textContent).toBe(
    "You do not have permission to change links in this project.",
  );
  expect(linked).not.toHaveBeenCalled();
});
