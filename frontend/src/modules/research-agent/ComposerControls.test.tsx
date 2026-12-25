/**
 * The model picker has to stay inside the window.
 *
 * The list is the whole available registry -- several hundred entries once
 * OpenRouter is configured -- and the menu opens UPWARD from the composer. An
 * uncapped list therefore grew off the top of the screen, and the entries at
 * its start could not be reached at all.
 */

import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { ComposerControls } from "./ComposerControls";
import { modelGroups } from "./modelGroups";
import type { AgentModelOption } from "./useAgentRunSettings";

const SOURCE = readFileSync(
  join(dirname(fileURLToPath(import.meta.url)), "ComposerControls.tsx"),
  "utf8",
);

const MODELS: AgentModelOption[] = Array.from({ length: 400 }, (_, i) => ({
  provider: "openrouter",
  model_id: `vendor/model-${i}`,
  display_name: `Vendor Model ${i}`,
  supports_vision: i % 3 === 0,
  context_window: 128_000,
  is_default: i === 0,
  funding: "included",
}));

function markup(props: Partial<Parameters<typeof ComposerControls>[0]> = {}) {
  return renderToStaticMarkup(
    <ComposerControls
      permissionMode="auto"
      onPermissionModeChange={() => {}}
      models={MODELS}
      modelId={null}
      modelLabel="Default"
      onModelChange={() => {}}
      {...props}
    />,
  );
}

describe("ComposerControls", () => {
  it("renders the picker without throwing on a full registry", () => {
    expect(markup()).toContain("Default");
  });

  it("bounds the menu height and lets it scroll", () => {
    // Read from source rather than by opening the menu: the popup only mounts
    // on click, and this is a layout contract where the two halves are
    // meaningless apart -- a capped height without overflow clips the list
    // unreachably, and overflow without a cap does nothing at all.
    const popup = SOURCE.split("\n").find(
      (line) => line.includes("absolute bottom-full") && line.includes("<div"),
    );
    expect(popup, "popup container not found").toBeDefined();
    expect(popup).toMatch(/max-h-\[/);
    expect(popup).toContain("overflow-y-auto");
  });

  it("puts covered models first and only counts the ones nothing pays for", () => {
    const row = (
      model_id: string,
      funding: AgentModelOption["funding"],
      is_default = false,
    ): AgentModelOption => ({
      provider: "azure_openai",
      model_id,
      display_name: model_id,
      supports_vision: false,
      context_window: 128_000,
      is_default,
      funding,
    });
    const groups = modelGroups([
      row("gpt-6-luna", "included", true),
      row("gpt-6.1-terra", "own_key"),
      row("gpt-4.1", "unavailable"),
      row("o4", "unavailable"),
    ]);
    expect(groups.restricted).toBe(true);
    expect(groups.included.map((m) => m.model_id)).toEqual(["gpt-6-luna"]);
    expect(groups.ownKey.map((m) => m.model_id)).toEqual(["gpt-6.1-terra"]);
    expect(groups.unavailable).toBe(2);
    expect(groups.defaultModel?.model_id).toBe("gpt-6-luna");
  });

  it("keeps one flat list when Lodge pays for every model", () => {
    const groups = modelGroups(MODELS);
    expect(groups.restricted).toBe(false);
    expect(groups.included).toHaveLength(400);
    expect(groups.unavailable).toBe(0);
  });
});
