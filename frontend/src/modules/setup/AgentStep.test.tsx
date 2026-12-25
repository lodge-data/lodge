// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { AgentChoice, ProjectSetupState } from "./api";

const api = vi.hoisted(() => ({
  fetchSetupState: vi.fn(),
  saveSetupAgent: vi.fn(),
}));
vi.mock("./api", () => api);
const aiSetup = vi.hoisted(() => ({
  getAISetup: vi.fn(),
  connectAgentModel: vi.fn(),
  connectEmbeddingModel: vi.fn(),
}));
vi.mock("@/modules/admin/ai/aiSetupApi", async (importOriginal) => ({
  ...(await importOriginal<object>()),
  ...aiSetup,
}));
const access = vi.hoisted(() => ({ systemAdmin: false }));
vi.mock("@/hooks/useAdminAccess", () => ({
  useAdminCan: () => ({ can: () => true }),
  useAdminAccess: () => ({ access: { systemAdmin: access.systemAdmin } }),
}));

const { AgentStep } = await import("./AgentStep");

function state(connections: AgentChoice[], choice: AgentChoice | null = null): ProjectSetupState {
  return {
    project_id: "p1",
    engagement_id: "e1",
    goal: "Weekly order report",
    agent_choice: choice,
    agent_connections: connections,
    steps: [
      {
        key: "agent",
        status: connections.length ? "done" : "todo",
        detail: connections[0] ?? null,
      },
    ],
    complete: false,
    data_map_ready: false,
    plan_tier: "business",
    seats_used: 2,
    seats_limit: null,
    signup_goal: null,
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
});

beforeEach(() => {
  aiSetup.getAISetup.mockResolvedValue(aiStatus({ customer_only: false }));
});

function aiStatus(overrides: { customer_only: boolean; connected?: boolean }) {
  const route = {
    provider: overrides.connected ? "openai" : null,
    model: overrides.connected ? "gpt-test" : null,
    connected: !!overrides.connected,
  };
  return {
    customer_only: overrides.customer_only,
    lodge_ai_ready: !overrides.customer_only,
    agent: route,
    embedding: { ...route, locked: false },
    providers: [{ provider: "openai", label: "OpenAI", key_saved: !!overrides.connected }],
    agent_models: [{ provider: "openai", model: "gpt-test", vision: false }],
    embedding_models: [
      { provider: "openai", model: "text-embedding-3-small", label: "OpenAI small" },
    ],
  };
}

afterEach(async () => {
  await act(async () => root.unmount());
  container.remove();
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: false });
  vi.clearAllMocks();
});

async function renderStep(setup: ProjectSetupState, canRecordChoice: boolean) {
  const onSaved = vi.fn();
  await act(async () =>
    root.render(
      <MemoryRouter>
        <AgentStep
          projectId="p1"
          projectName="Shop"
          canRecordChoice={canRecordChoice}
          setup={setup}
          onSaved={onSaved}
        />
      </MemoryRouter>,
    ),
  );
  return onSaved;
}

function button(label: string): HTMLButtonElement {
  const found = Array.from(container.querySelectorAll("button")).find(
    (item) => item.textContent === label,
  );
  if (!found) throw new Error(`No button ${label}`);
  return found;
}

async function clickIAddedIt() {
  await act(async () => button("Claude.ai, ChatGPT or Gemini").click());
  await act(async () => button("I added it").click());
}

describe("AgentStep chat assistant check", () => {
  it("explains the approval scope and optional project limit", async () => {
    await renderStep(state([]), true);
    await act(async () => button("Claude.ai, ChatGPT or Gemini").click());
    expect(container.textContent).toContain("access your permitted projects in this organization");
    expect(container.textContent).toContain("limit it to one project, choose Advanced");
  });

  it("shows Gemini web MCP instructions and availability requirements", async () => {
    await renderStep(state([]), true);
    await act(async () => button("Claude.ai, ChatGPT or Gemini").click());
    expect(container.textContent).toContain("Gemini web: open Settings, then Connected Apps");
    expect(container.textContent).toContain("Custom apps");
    expect(container.textContent).toContain("type @ and select Lodge");
    expect(container.textContent).toContain("personal Google Account");
    expect(container.textContent).toContain("Work and school accounts are not supported");
    expect(container.querySelector('pre')?.textContent).toMatch(/\/api\/mcp$/);
    expect(container.textContent).not.toContain("gemini mcp add");
  });

  it("does not inherit a teammate's AI choice without an own connection", async () => {
    await renderStep(state([], "chat_assistant"), false);
    expect(container.querySelector('[role="radio"][aria-checked="true"]')?.textContent)
      .toBe("Lodge's built-in agent");
  });

  it("starts with the person's connection when the project prefers another AI", async () => {
    await renderStep(state(["chat_assistant"], "coding_agent"), false);
    expect(container.querySelector('[role="radio"][aria-checked="true"]')?.textContent)
      .toBe("Claude.ai, ChatGPT or Gemini");
  });

  it("says plainly when Lodge has no connection from this person", async () => {
    // A teammate's recorded choice is on the project; this person has nothing.
    const fresh = state([], "chat_assistant");
    api.fetchSetupState.mockResolvedValue(fresh);
    const onSaved = await renderStep(state([], "chat_assistant"), true);

    await clickIAddedIt();

    expect(api.fetchSetupState).toHaveBeenCalledWith("p1");
    expect(onSaved).toHaveBeenCalledWith(fresh);
    expect(api.saveSetupAgent).not.toHaveBeenCalled();
    expect(container.textContent).toContain("No connection from you yet.");
  });

  it("records the project's choice once the person's connection is found", async () => {
    const connected = state(["chat_assistant"]);
    const recorded = state(["chat_assistant"], "chat_assistant");
    api.fetchSetupState.mockResolvedValue(connected);
    api.saveSetupAgent.mockResolvedValue(recorded);
    const onSaved = await renderStep(state([]), true);

    await clickIAddedIt();

    expect(api.saveSetupAgent).toHaveBeenCalledWith("p1", "chat_assistant");
    expect(onSaved).toHaveBeenCalledTimes(1);
    expect(onSaved).toHaveBeenCalledWith(recorded);
    expect(container.textContent).not.toContain("No connection from you yet.");
  });

  it("does not try to record the choice for a person who cannot manage it", async () => {
    const connected = state(["chat_assistant"]);
    api.fetchSetupState.mockResolvedValue(connected);
    const onSaved = await renderStep(state([]), false);

    await clickIAddedIt();

    expect(api.saveSetupAgent).not.toHaveBeenCalled();
    expect(onSaved).toHaveBeenCalledWith(connected);
  });

  it("shows this person's own connection as connected", async () => {
    await renderStep(state(["chat_assistant"]), false);
    expect(container.textContent).toContain("You have connected this.");
  });
});


describe("AgentStep in a workspace that brings its own AI", () => {
  it("asks to connect the AI before opening the built-in agent", async () => {
    aiSetup.getAISetup.mockResolvedValue(aiStatus({ customer_only: true }));
    await renderStep(state([]), true);

    expect(container.textContent).toContain("First connect the chat and search models");
    expect(() => button("Open the built-in agent")).toThrow();

    await act(async () => button("Connect your AI").click());
    expect(document.body.textContent).toContain("Chat model");
  });

  it("opens the built-in agent once the AI is connected", async () => {
    aiSetup.getAISetup.mockResolvedValue(aiStatus({ customer_only: true, connected: true }));
    await renderStep(state([]), true);
    expect(button("Open the built-in agent")).toBeTruthy();
  });

  it("never asks a Lodge operator, who belongs to no workspace", async () => {
    access.systemAdmin = true;
    try {
      await renderStep(state([]), true);
      expect(aiSetup.getAISetup).not.toHaveBeenCalled();
      expect(container.textContent).not.toContain("Connect your AI");
    } finally {
      access.systemAdmin = false;
    }
  });

  it("never asks a Lodge-funded workspace to connect AI", async () => {
    await renderStep(state([]), true);
    expect(container.textContent).not.toContain("Connect your AI");
  });
});
