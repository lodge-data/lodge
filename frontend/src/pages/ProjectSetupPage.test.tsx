import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";

import type { ProjectSetupState, SetupStepKey } from "@/modules/setup/api";

const hook = vi.hoisted(() => ({ value: { setup: null, error: null } as unknown }));

vi.mock("@/modules/setup/useProjectSetup", () => ({
  useProjectSetup: () => ({
    ...(hook.value as object),
    apply: () => {},
    refresh: () => {},
  }),
}));
// The hidden-records card reads the signed-in person's access settings; its
// own tests cover it.
vi.mock("@/modules/admin/dataAccess/HiddenRecordsCard", () => ({
  HiddenRecordsCard: ({ mode }: { mode?: string }) => (
    <div data-testid="hidden-records-stub" data-mode={mode ?? "inline"} />
  ),
}));
vi.mock("@/modules/setup/DecisionInbox", () => ({
  DecisionInbox: ({ focusId }: { focusId: string | null }) => (
    <div data-testid="inbox-stub" data-focus={focusId ?? ""} />
  ),
}));
vi.mock("@/hooks/useActiveProject", () => ({
  useActiveProject: () => ({ activeProjectId: "p1", activeProject: { name: "Shop" } }),
}));

const { ProjectSetupPage } = await import("./ProjectSetupPage");

const KEYS: SetupStepKey[] = [
  "goal",
  "agent",
  "data",
  "first_app",
  "team",
];

function state(done: SetupStepKey[]): ProjectSetupState {
  return {
    project_id: "p1",
    engagement_id: null,
    goal: null,
    agent_choice: null,
    agent_connections: [],
    steps: KEYS.map((key) => ({
      key,
      status: done.includes(key) ? "done" : "todo",
      detail: null,
    })),
    complete: done.length === KEYS.length,
    data_map_ready: false,
    plan_tier: "business",
    seats_used: 1,
    seats_limit: 5,
    signup_goal: null,
    pending_input_requests: 0,
    unapproved_access_changes: 0,
  };
}

function render(url = "/projects/p1/setup") {
  return renderToStaticMarkup(
    <MemoryRouter initialEntries={[url]}>
      <Routes>
        <Route path="/projects/:projectId/setup" element={<ProjectSetupPage />} />
      </Routes>
    </MemoryRouter>,
  );
}

describe("ProjectSetupPage", () => {
  it("shows skeletons while setup loads", () => {
    hook.value = { setup: null, error: null };
    const html = render();
    expect(html).toContain("Loading setup");
    expect(html).not.toContain("setup-step-goal");
  });

  it("lists all five steps with progress when incomplete", () => {
    hook.value = { setup: state(["goal", "agent"]), error: null };
    const html = render();
    for (const key of KEYS) expect(html).toContain(`setup-step-${key}`);
    expect(html).toContain("2 of 5 done");
    expect(html.match(/data-status="done"/g)).toHaveLength(2);
    expect(html.match(/data-status="todo"/g)).toHaveLength(3);
    expect(html).not.toContain("setup-data-map-unlocked");
  });

  it("shows the Data Map as unlocked once it has kinds of items", () => {
    hook.value = {
      setup: { ...state(["goal", "agent", "data"]), data_map_ready: true },
      error: null,
    };
    const html = render();
    expect(html).toContain("setup-data-map-unlocked");
    expect(html).toContain("Open the Data Map");
  });

  it("labels the completed checklist without claiming the app is ready", () => {
    hook.value = { setup: state(KEYS), error: null };
    expect(render()).toContain("Setup checklist complete");
  });

  it("shows a retry when loading fails", () => {
    hook.value = { setup: null, error: "Boom" };
    const html = render();
    expect(html).toContain("Boom");
    expect(html).toContain("Try again");
  });

  it("shows a retry when a refresh fails after setup was loaded", () => {
    hook.value = { setup: state([]), error: "Connection lost" };
    const html = render();
    expect(html).toContain("Unable to update setup. Try again.");
    expect(html).toContain("Try again");
    expect(html).toContain("setup-step-goal");
  });

  it("hands the request id to the inbox", () => {
    hook.value = { setup: state([]), error: null };
    expect(render("/projects/p1/setup?request=abc")).toContain('data-focus="abc"');
  });

  it("renders hidden-record notices in link mode instead of inline approvals", () => {
    hook.value = { setup: state([]), error: null };
    const html = render();
    expect(html).toContain('data-testid="hidden-records-stub"');
    expect(html).toContain('data-mode="link"');
  });
});
