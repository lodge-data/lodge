// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const apiFetch = vi.hoisted(() => vi.fn());
vi.mock("@/api/client", async (importOriginal) => ({
  ...(await importOriginal<object>()),
  apiFetch,
}));

const { PlatformAISetup } = await import("./PlatformAISetup");

let settings: Record<string, string>;
let test: { ok: boolean; detail?: string };
let container: HTMLDivElement;
let root: Root;

function catalogModel(provider: string, modelId: string, tools = true) {
  return {
    id: `${provider}-${modelId}`,
    provider,
    model_id: modelId,
    display_name: modelId,
    supports_tools: tools,
    enabled: true,
    available: !!settings[`provider_${provider}_api_key`],
  };
}

beforeEach(async () => {
  settings = {};
  test = { ok: true };
  apiFetch.mockImplementation(async (path: string, init?: RequestInit) => {
    if (path === "/admin/models") {
      return [
        catalogModel("openai", "gpt-test"),
        catalogModel("openai", "embed-test", false),
        catalogModel("azure_openai", "gpt-azure"),
        catalogModel("chatgpt_codex", "codex-test"),
      ];
    }
    if (path === "/admin/config" && init?.method === "PATCH") {
      const { key, value } = JSON.parse(String(init.body));
      settings[key] = value;
      return {};
    }
    if (path === "/admin/config") {
      return {
        system: {},
        editable: Object.entries(settings).map(([key, value]) => ({ key, value, is_set: true })),
      };
    }
    return test;
  });
  container = document.createElement("div");
  document.body.append(container);
  root = createRoot(container);
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  await act(async () => root.render(<PlatformAISetup />));
});

afterEach(async () => {
  await act(async () => root.unmount());
  container.remove();
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: false });
  vi.clearAllMocks();
});

function field<T extends HTMLElement>(name: string): T {
  const found = container.querySelector<T>(`[data-testid="platform-ai-${name}"]`);
  if (!found) throw new Error(`no ${name}`);
  return found;
}

async function fill(name: string, value: string) {
  const element = field<HTMLInputElement | HTMLSelectElement>(name);
  const prototype = Object.getPrototypeOf(element);
  await act(async () => {
    Object.getOwnPropertyDescriptor(prototype, "value")?.set?.call(element, value);
    element.dispatchEvent(new Event(name === "key" ? "input" : "change", { bubbles: true }));
  });
}

async function submit() {
  await act(async () => field<HTMLButtonElement>("submit").click());
}

describe("PlatformAISetup", () => {
  it("offers keyed providers and tool-capable models, and picks no model itself", async () => {
    const options = (name: string) =>
      [...field<HTMLSelectElement>(name).options].map((option) => option.value);

    expect(options("provider")).toEqual(["openai", "azure_openai"]);
    expect(options("model")).toEqual(["", "gpt-test"]);
    await fill("key", "sk-test");
    expect(field<HTMLButtonElement>("submit").disabled).toBe(true);
  });

  it("makes the model the default once the key works", async () => {
    await fill("key", "sk-test");
    await fill("model", "gpt-test");
    await submit();

    expect(settings).toEqual({
      provider_openai_api_key: "sk-test",
      agent_model: "openai:gpt-test",
    });
    expect(field("status").textContent).toBe("openai gpt-test");
    // Inside a project too, every call is made for the installation.
    for (const [, init] of apiFetch.mock.calls) {
      expect(init.headers).toEqual({ "X-Tenant-Id": "" });
    }
    expect(container.querySelector("form")).toBeNull();
  });

  it("shows the provider's reason and leaves the model unset when the key fails", async () => {
    test = { ok: false, detail: '{"error": {"message": "Incorrect API key provided"' };
    await fill("key", "sk-wrong");
    await fill("model", "gpt-test");
    await submit();

    expect(container.querySelector('[role="alert"]')?.textContent).toBe(
      "Incorrect API key provided",
    );
    expect(settings.agent_model).toBeUndefined();
  });
});
