import { afterEach, describe, expect, it, vi } from "vitest";

import type { AgentModelOption } from "./useAgentRunSettings";
import { readAgentRunSettings, usableStoredModel } from "./useAgentRunSettings";

const originalWindow = globalThis.window;

afterEach(() => {
  vi.restoreAllMocks();
  if (originalWindow === undefined) {
    delete (globalThis as { window?: Window }).window;
  } else {
    Object.defineProperty(globalThis, "window", {
      configurable: true,
      value: originalWindow,
    });
  }
});

describe("agent run settings", () => {
  it("defaults chat runs to auto mode", () => {
    if (originalWindow !== undefined) {
      delete (globalThis as { window?: Window }).window;
    }

    expect(readAgentRunSettings().permissionMode).toBe("auto");
  });

  it("preserves an explicit operator mode", () => {
    Object.defineProperty(globalThis, "window", {
      configurable: true,
      value: {
        localStorage: {
          getItem: vi.fn((key: string) =>
            key === "lodge.agent.permissionMode" ? "approve" : null,
          ),
        },
      },
    });

    expect(readAgentRunSettings().permissionMode).toBe("approve");
  });

  it("drops a remembered model this organization cannot pay for", () => {
    const row = (model_id: string, funding: AgentModelOption["funding"]): AgentModelOption => ({
      provider: "azure_openai",
      model_id,
      display_name: model_id,
      supports_vision: false,
      context_window: 128_000,
      is_default: false,
      funding,
    });
    const rows = [
      row("gpt-6-luna", "included"),
      row("gpt-6.1-terra", "own_key"),
      row("gpt-4.1", "unavailable"),
    ];
    expect(usableStoredModel(rows, "azure_openai:gpt-6-luna")).toBe("azure_openai:gpt-6-luna");
    expect(usableStoredModel(rows, "azure_openai:gpt-6.1-terra")).toBe("azure_openai:gpt-6.1-terra");
    expect(usableStoredModel(rows, "azure_openai:gpt-4.1")).toBeNull();
    expect(usableStoredModel(rows, "openai:gone")).toBeNull();
    expect(usableStoredModel(rows, null)).toBeNull();
  });
});
