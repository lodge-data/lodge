// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { AISetupStatus } from "./aiSetupApi";

const api = vi.hoisted(() => ({
  connectAgentModel: vi.fn(),
  connectEmbeddingModel: vi.fn(),
}));
vi.mock("./aiSetupApi", async (importOriginal) => ({
  ...(await importOriginal<object>()),
  ...api,
}));

const { ConnectAIWalkthrough } = await import("./ConnectAIWalkthrough");

function status(overrides: Partial<AISetupStatus> = {}): AISetupStatus {
  return {
    customer_only: true,
    lodge_ai_ready: false,
    agent: { provider: null, model: null, connected: false },
    embedding: { provider: null, model: null, connected: false, locked: false },
    providers: [
      { provider: "openai", label: "OpenAI", key_saved: false },
      { provider: "azure_openai", label: "Azure OpenAI", key_saved: false },
    ],
    agent_models: [
      { provider: "openai", model: "gpt-test", vision: true },
      { provider: "azure_openai", model: "gpt-azure", vision: false },
    ],
    embedding_models: [
      { provider: "openai", model: "text-embedding-3-small", label: "OpenAI small" },
      { provider: "openai", model: "text-embedding-3-large", label: "OpenAI large" },
    ],
    ...overrides,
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

afterEach(async () => {
  await act(async () => root.unmount());
  container.remove();
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: false });
  vi.clearAllMocks();
});

async function render(value: AISetupStatus) {
  const onClose = vi.fn();
  const onSaved = vi.fn();
  await act(async () =>
    root.render(<ConnectAIWalkthrough status={value} onClose={onClose} onSaved={onSaved} />),
  );
  return { onClose, onSaved };
}

function byTestId<T extends HTMLElement>(id: string): T {
  const found = document.body.querySelector<T>(`[data-testid="${id}"]`);
  if (!found) throw new Error(`No element ${id}`);
  return found;
}

function button(label: string): HTMLButtonElement {
  const found = Array.from(document.body.querySelectorAll("button")).find(
    (item) => item.textContent?.trim() === label,
  );
  if (!found) throw new Error(`No button ${label}`);
  return found;
}

async function type(id: string, value: string) {
  const input = byTestId<HTMLInputElement>(id);
  const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set;
  await act(async () => {
    setter?.call(input, value);
    input.dispatchEvent(new Event("input", { bubbles: true }));
  });
}

describe("ConnectAIWalkthrough", () => {
  it("cannot continue without a key when none is saved", async () => {
    await render(status());
    expect(button("Continue").disabled).toBe(true);
    await type("connect-ai-chat-key", "sk-own");
    expect(button("Continue").disabled).toBe(false);
  });

  it("reuses the chat key for a search model from the same provider and saves both", async () => {
    const saved = status({
      agent: { provider: "openai", model: "gpt-test", connected: true },
    });
    api.connectAgentModel.mockResolvedValue(saved);
    api.connectEmbeddingModel.mockResolvedValue(saved);
    const { onSaved, onClose } = await render(status());

    await type("connect-ai-chat-key", "sk-own");
    await act(async () => button("Continue").click());
    expect(button("Continue").disabled).toBe(false);
    await act(async () => button("Continue").click());
    expect(byTestId("connect-ai-review").textContent).toContain("New key");
    await act(async () => byTestId<HTMLButtonElement>("connect-ai-submit").click());

    expect(api.connectAgentModel).toHaveBeenCalledWith({
      provider: "openai",
      model: "gpt-test",
      api_key: "sk-own",
    });
    expect(api.connectEmbeddingModel).toHaveBeenCalledWith({
      provider: "openai",
      model: "text-embedding-3-small",
      api_key: "sk-own",
    });
    expect(onSaved).toHaveBeenCalledWith(saved);
    expect(onClose).toHaveBeenCalled();
  });

  it("says the search step reuses the chat key that was typed, not a saved one", async () => {
    await render(status());

    await type("connect-ai-chat-key", "sk-own");
    await act(async () => button("Continue").click());

    expect(byTestId<HTMLInputElement>("connect-ai-search-key").placeholder).toBe(
      "Leave blank to use the key you entered for the chat model",
    );
  });

  it("offers to keep a key that is already saved", async () => {
    await render(
      status({ providers: [{ provider: "openai", label: "OpenAI", key_saved: true }] }),
    );

    expect(byTestId<HTMLInputElement>("connect-ai-chat-key").placeholder).toBe(
      "Leave blank to keep the saved key",
    );
  });

  it("requires an https endpoint for a deployment-specific provider", async () => {
    await render(status());
    const provider = byTestId<HTMLSelectElement>("connect-ai-chat-provider");
    await act(async () => {
      provider.value = "azure_openai";
      provider.dispatchEvent(new Event("change", { bubbles: true }));
    });
    await type("connect-ai-chat-key", "sk-own");
    await type("connect-ai-chat-endpoint", "http://example.com/v1");
    expect(button("Continue").disabled).toBe(true);
    await type("connect-ai-chat-endpoint", "https://example.openai.azure.com/openai/v1");
    expect(button("Continue").disabled).toBe(false);
  });

  it("offers only the current search model once vectors exist", async () => {
    await render(
      status({
        providers: [{ provider: "openai", label: "OpenAI", key_saved: true }],
        agent: { provider: "openai", model: "gpt-test", connected: true },
        embedding: {
          provider: "openai",
          model: "text-embedding-3-large",
          connected: true,
          locked: true,
        },
      }),
    );
    await act(async () => button("Continue").click());
    const select = byTestId<HTMLSelectElement>("connect-ai-search-model");
    expect(select.disabled).toBe(true);
    expect(Array.from(select.options).map((option) => option.value)).toEqual([
      "openai:text-embedding-3-large",
    ]);
  });

  it("keeps the walkthrough open with the provider's reason when a key is rejected", async () => {
    api.connectAgentModel.mockRejectedValue(new Error("The provider rejected this API key."));
    const { onClose } = await render(
      status({ providers: [{ provider: "openai", label: "OpenAI", key_saved: true }] }),
    );
    await act(async () => button("Continue").click());
    await act(async () => button("Continue").click());
    await act(async () => byTestId<HTMLButtonElement>("connect-ai-submit").click());

    expect(document.body.textContent).toContain("The provider rejected this API key.");
    expect(api.connectEmbeddingModel).not.toHaveBeenCalled();
    expect(onClose).not.toHaveBeenCalled();
  });
});
