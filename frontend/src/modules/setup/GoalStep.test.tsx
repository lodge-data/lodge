// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { ProjectSetupState } from "./api";

const api = vi.hoisted(() => ({ saveSetupGoal: vi.fn() }));
vi.mock("./api", () => api);

const { GoalStep } = await import("./GoalStep");

function state(goal: string | null, signupGoal: string | null = null): ProjectSetupState {
  return {
    project_id: "p1",
    engagement_id: null,
    goal,
    agent_choice: null,
    agent_connections: [],
    steps: [{ key: "goal", status: goal ? "done" : "todo", detail: goal }],
    complete: false,
    data_map_ready: false,
    plan_tier: "business",
    seats_used: 1,
    seats_limit: 5,
    signup_goal: signupGoal,
    pending_input_requests: 0,
    unapproved_access_changes: 0,
  };
}

let container: HTMLDivElement;
let root: Root;

beforeEach(() => {
  container = document.createElement("div");
  document.body.append(container);
  root = createRoot(container);
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  api.saveSetupGoal.mockReset();
});

afterEach(() => {
  act(() => root.unmount());
  container.remove();
});

function render(setup: ProjectSetupState, onSaved = vi.fn()) {
  act(() => 
    root.render(
      <MemoryRouter>
        <GoalStep projectId="p1" setup={setup} onSaved={onSaved} />
      </MemoryRouter>,
    ),
  );
  return onSaved;
}

function button(name: string): HTMLButtonElement | undefined {
  return [...container.querySelectorAll("button")].find(
    (item) => item.textContent?.trim() === name,
  );
}

describe("GoalStep", () => {
  it("asks for a goal instead of saving an empty one", async () => {
    render(state(null));
    const save = button("Save goal");
    expect(save?.disabled).toBe(false);
    await act(async () => save?.click());
    expect(api.saveSetupGoal).not.toHaveBeenCalled();
    expect(container.querySelector('[role="alert"]')?.textContent).toBe(
      "Write what you want to get done first.",
    );
    expect(document.activeElement).toBe(container.querySelector("textarea"));
  });

  it("fills the goal from an example and saves it", async () => {
    const next = state("Track work orders across our shops and flag the late ones");
    api.saveSetupGoal.mockResolvedValue(next);
    const onSaved = render(state(null));
    await act(async () =>
      button("Track work orders across our shops and flag the late ones")?.click(),
    );
    expect(container.querySelector("textarea")?.value).toBe(
      "Track work orders across our shops and flag the late ones",
    );
    await act(async () => button("Save goal")?.click());
    expect(api.saveSetupGoal).toHaveBeenCalledWith(
      "p1",
      "Track work orders across our shops and flag the late ones",
    );
    expect(onSaved).toHaveBeenCalledWith(next);
  });

  it("shows a saved goal as saved rather than a dead button", () => {
    render(state("Weekly order report"));
    expect(button("Save goal")).toBeUndefined();
    expect(container.querySelector('[role="status"]')?.textContent).toContain("Saved");
    const start = [...container.querySelectorAll("a")].find((link) => link.textContent === "Start building");
    expect(start?.getAttribute("href")).toBe("/projects/p1/welcome");
  });

  it("offers to confirm the goal given at signup", () => {
    render(state(null, "Weekly order report"));
    expect(button("Save goal")).toBeDefined();
    expect(container.textContent).toContain(
      "From your signup. Change it if it is no longer right.",
    );
  });
});
