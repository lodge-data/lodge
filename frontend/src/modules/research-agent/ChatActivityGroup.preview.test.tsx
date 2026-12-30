// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, expect, it, vi } from "vitest";
import type { ContentBlock } from "@/hooks/useResearchStream";
import { ToolGroup } from "./ChatActivityGroup";

vi.mock("@/lib/i18n", async (importOriginal) => ({
  ...await importOriginal<typeof import("@/lib/i18n")>(),
  useI18n: () => ({ t: (text: string) => text }),
}));
vi.mock("@/modules/agent-activity/AgentActivityTranscript", () => ({
  AgentActivityTranscript: () => null,
  ActivityWorkBadges: () => null,
}));

Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
const host = document.createElement("div");
const root = createRoot(host);
afterEach(async () => { await act(async () => root.render(null)); });

it("runs a live nested preview command once, but never replays a saved or failed result", async () => {
  const apply = vi.fn();
  const command = { action: "run_preview", workspace_id: "app", workspace_revision: 4 };
  const block = (id: string, autoApply: boolean, isError = false): ContentBlock => ({
    type: "tool_result", tool: "control_app_workspace", toolCallId: id,
    autoApply, isError, result: { command },
  });
  const render = async (blocks: ContentBlock[]) => {
    await act(async () => root.render(
      <ToolGroup blocks={blocks.map((value, index) => ({ block: value, index }))}
        toolInputByCallId={new Map()} onWorkspaceCommand={apply} projectId="project" />,
    ));
  };
  await render([block("live-preview-test", true)]);
  expect(apply).toHaveBeenCalledExactlyOnceWith(command);
  await render([block("live-preview-test", true)]);
  await render([block("saved-preview-test", false), block("failed-preview-test", true, true)]);
  expect(apply).toHaveBeenCalledTimes(1);
});

it("lists the steps while they happen when asked to, folds them after, and keeps the reader's choice", async () => {
  const block: ContentBlock = { type: "tool_result", tool: "execute", toolCallId: "one", isError: false, result: {} };
  const render = async (live: boolean, key: string) => {
    await act(async () => root.render(
      <ToolGroup key={key} blocks={[{ block, index: 0 }]} toolInputByCallId={new Map()} projectId="project"
        openWhileWorking liveStatus={live ? { label: "Working", phase: "tool" } as never : null} />,
    ));
  };
  const toggle = () => host.querySelector<HTMLButtonElement>("button[aria-expanded]")!;
  await render(true, "a");
  expect(toggle().getAttribute("aria-expanded")).toBe("true");
  await render(false, "a");
  expect(toggle().getAttribute("aria-expanded")).toBe("false");
  await render(true, "b");
  await act(async () => toggle().click());
  expect(toggle().getAttribute("aria-expanded")).toBe("false");
});
