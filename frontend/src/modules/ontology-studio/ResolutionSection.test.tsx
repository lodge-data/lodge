// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { setApiFetchTransport } from "@/api/client";
import type { StudioNavigatePayload, StudioSectionProps } from "./api";
import { ResolutionSection } from "./ResolutionSection";
vi.mock("./ResolutionSetupDialog", () => ({
  ResolutionSetupDialog: () => null,
}));
vi.mock("./ResolutionPolicyPanel", () => ({
  ResolutionPolicyPanel: ({ entityTypeLabel }: { entityTypeLabel: string }) => (
    <p>{entityTypeLabel}</p>
  ),
}));
vi.mock("./ResolutionNameRulesPanel", () => ({
  ResolutionNameRulesPanel: () => null,
}));
vi.mock("./ResolutionRunPanel", () => ({ ResolutionRunPanel: () => null }));
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });

type Stats = {
  proposed_by_type: Record<string, number>;
  active_runs_by_type: Record<string, string>;
};
const EMPTY_STATS: Stats = { proposed_by_type: {}, active_runs_by_type: {} };

let root: Root, host: HTMLDivElement;
let stats: Promise<Stats>;
let entityTypes: Array<Record<string, unknown>>;
let contractRequests: string[];

function entityType(name: string, label: string, deprecated = false) {
  return {
    name,
    display_name: label,
    properties: [],
    parent_type: null,
    deprecated_at: deprecated ? "2026-10-01T00:00:00Z" : null,
  };
}

beforeEach(() => {
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
  stats = Promise.resolve(EMPTY_STATS);
  entityTypes = [entityType("type_a", "Type A")];
  contractRequests = [];
  setApiFetchTransport(async (path) => {
    if (path.includes("/admin/entity-types")) return Response.json(entityTypes);
    if (path.includes("/entity-resolution-decisions/stats")) {
      return Response.json({ by_status: {}, ...(await stats) });
    }
    if (path.includes("/admin/entity-resolution-contracts")) {
      contractRequests.push(
        new URLSearchParams(path.split("?")[1]).get("entity_type_name") ?? "",
      );
    }
    return Response.json([]);
  });
});
afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
  setApiFetchTransport(null);
});
async function render(payload?: StudioNavigatePayload) {
  const props = {
    projectId: "project",
    refreshToken: 0,
    requestRefresh: () => {},
    navigatePayload: payload,
  } as StudioSectionProps;
  await act(async () => root.render(<ResolutionSection {...props} />));
}
function trigger() {
  return host.querySelector<HTMLButtonElement>(
    '[aria-label="Entity type to resolve"]',
  )!;
}
async function openPicker() {
  await act(async () => {
    trigger().dispatchEvent(
      new KeyboardEvent("keydown", { key: "Enter", bubbles: true }),
    );
  });
  return [...document.querySelectorAll('[role="menuitemradio"]')].map(
    (item) => item.textContent,
  );
}

it("keeps the any-type matching target selected after schema loading", async () => {
  await render({ entityType: "*", tab: "setup" });
  expect(trigger().textContent).toBe("Any object type");
});

it("follows another source's matching target when the section stays mounted", async () => {
  await render({ entityType: "type_a", tab: "setup" });
  expect(trigger().textContent).toBe("Type A");
  await render({ entityType: "*", tab: "setup" });
  expect(trigger().textContent).toBe("Any object type");
});

it("defaults to the type with the most decisions waiting, with its count and run state", async () => {
  entityTypes = [
    entityType("agreement", "Agreement"),
    entityType("person", "Person"),
    entityType("team", "Team"),
  ];
  stats = Promise.resolve({
    proposed_by_type: { person: 27_418, team: 12 },
    active_runs_by_type: { person: "running" },
  });

  await render({ tab: "decisions" });

  expect(trigger().textContent).toBe("PersonRunning27k");
  // Agreement sorts first alphabetically but was never fetched: the panels
  // wait for the default instead of flashing an empty queue.
  expect(contractRequests).toEqual(["person"]);
});

it("lists types with pending decisions or a run first, busiest first", async () => {
  entityTypes = [
    entityType("agreement", "Agreement"),
    entityType("person", "Person"),
    entityType("team", "Team"),
    entityType("venue", "Venue"),
  ];
  stats = Promise.resolve({
    proposed_by_type: { person: 27_418, team: 12 },
    active_runs_by_type: { venue: "queued" },
  });

  await render({ tab: "decisions" });
  const items = await openPicker();

  expect(items).toEqual([
    "Person27k",
    "Team12",
    "VenueQueued",
    "Agreement",
    "Any object type",
  ]);
  expect(document.body.textContent).toContain("Pending review or running");
});

it("keeps a deep-linked type instead of jumping to the busiest one", async () => {
  entityTypes = [
    entityType("agreement", "Agreement"),
    entityType("person", "Person"),
  ];
  stats = Promise.resolve({
    proposed_by_type: { person: 500 },
    active_runs_by_type: {},
  });

  await render({ entityType: "agreement", tab: "setup" });

  expect(trigger().textContent).toBe("Agreement");
});

it("shows skeletons while the counts load, then lets them trail in", async () => {
  entityTypes = [
    entityType("agreement", "Agreement"),
    entityType("person", "Person"),
  ];
  let release!: (value: Stats) => void;
  stats = new Promise((resolve) => (release = resolve));

  await render({ entityType: "agreement", tab: "setup" });
  expect(trigger().textContent).toBe("Agreement");
  expect(trigger().querySelector(".animate-pulse")).not.toBeNull();

  await act(async () =>
    release({ proposed_by_type: { agreement: 3 }, active_runs_by_type: {} }),
  );
  expect(trigger().querySelector(".animate-pulse")).toBeNull();
  expect(trigger().textContent).toBe("Agreement3");
});

it("lets the user choose a type while the busiest default is loading", async () => {
  entityTypes = [
    entityType("agreement", "Agreement"),
    entityType("person", "Person"),
  ];
  let release!: (value: Stats) => void;
  stats = new Promise((resolve) => (release = resolve));

  await render({ tab: "setup" });

  expect(
    host.querySelector(
      '[aria-label="Finding the type with the most decisions"]',
    ),
  ).not.toBeNull();
  expect(trigger().textContent).toBe("Choose object type");
  expect(contractRequests).toEqual([]);
  await openPicker();
  await act(async () => {
    [...document.querySelectorAll<HTMLElement>('[role="menuitemradio"]')]
      .find((item) => item.textContent === "Agreement")!
      .click();
  });
  expect(contractRequests).toEqual(["agreement"]);
  expect(trigger().textContent).toBe("Agreement");
  await act(async () =>
    release({ proposed_by_type: { person: 500 }, active_runs_by_type: {} }),
  );
  expect(trigger().textContent).toBe("Agreement");
});

it("keeps a deprecated type with open decisions reachable", async () => {
  entityTypes = [
    entityType("agreement", "Agreement"),
    entityType("legacy_person", "Legacy person", true),
  ];
  stats = Promise.resolve({
    proposed_by_type: { legacy_person: 40 },
    active_runs_by_type: {},
  });

  await render({ tab: "decisions" });

  expect(trigger().textContent).toBe("legacy_person40");
});

it("falls back to the first type when the counts cannot load", async () => {
  entityTypes = [
    entityType("agreement", "Agreement"),
    entityType("person", "Person"),
  ];
  stats = Promise.reject(new Error("stats down"));

  await render({ tab: "setup" });
  const items = await openPicker();

  expect(trigger().textContent).toBe("Agreement");
  expect(items).toEqual(["Agreement", "Person", "Any object type"]);
  expect(document.body.textContent).toContain("Review counts unavailable");
});
