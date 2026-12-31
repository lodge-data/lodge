// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { FIRST_PROGRESS, readProgress, saveProgress } from "./model";

const work = vi.hoisted(() => ({
  app: null as { id: string; name: string } | null,
  version: null,
  pending: 0,
}));
vi.mock("@/providers/AuthProvider", () => ({ useAuth: () => ({ user: { user_id: "u1" } }) }));
vi.mock("@/hooks/useProjectEntitlements", () => ({
  useProjectEntitlements: () => ({ has: () => true }),
}));
vi.mock("@/modules/setup/useProjectSetup", () => ({
  useProjectSetup: () => ({ setup: { pending_input_requests: work.pending } }),
}));
vi.mock("./useNewWork", () => ({ useNewWork: () => ({ app: work.app, version: work.version }) }));
vi.mock("./AppStage", () => ({ AppStage: () => null }));

const { OutsideBuildMount } = await import("./OutsideBuildMount");
await import("./OutsideBuildNotice");

let host: HTMLDivElement;
let root: Root;
beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  window.localStorage.clear();
  Object.assign(work, { app: null, pending: 0 });
  host = document.createElement("div");
  root = createRoot(host);
});
afterEach(() => act(async () => root.unmount()));

const show = () =>
  act(async () =>
    root.render(
      <MemoryRouter>
        <OutsideBuildMount projectId="p1" />
      </MemoryRouter>,
    ),
  );
const notice = () => host.querySelector('[data-testid="outside-build"]');
const press = (label: string) =>
  act(async () =>
    [...host.querySelectorAll<HTMLElement>("button, a")]
      .find((item) => (item.getAttribute("aria-label") ?? item.textContent) === label)
      ?.click(),
  );
const sent = () =>
  saveProgress("u1", "p1", { ...FIRST_PROGRESS, step: "build", ai: "claude", sent: true });

it("says nothing to someone whose AI is not building", async () => {
  await show();
  expect(notice()).toBeNull();
});

it("stays closed while they wait and comes back when the app is there", async () => {
  sent();
  await show();
  expect(notice()?.textContent).toContain("Claude is building");
  await press("Close");
  expect(notice()).toBeNull();
  work.app = { id: "a1", name: "Late orders" };
  await show();
  expect(notice()?.textContent).toContain("Late orders");
  await press("Open it");
  expect(notice()).toBeNull();
  expect(readProgress("u1", "p1")).toEqual(FIRST_PROGRESS);
});

it("comes back when the AI needs an answer", async () => {
  sent();
  await show();
  await press("Close");
  work.pending = 1;
  await show();
  expect(notice()?.textContent).toContain("Claude needs an answer from you");
});
