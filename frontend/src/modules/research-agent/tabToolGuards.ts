/**
 * Helpers that gate the tab-tool replay effect in ``ResearchView``.
 *
 * The tab-syncing agent tools (``open_workspace_tab``,
 * ``close_workspace_tab``, ``switch_active_workspace``,
 * ``read_workspace_state`` and the build router when it opens a
 * workspace) all return the full ``{tabs, active_tab_id}`` snapshot
 * in their ``tool_result`` payload. ``ResearchView`` watches the
 * latest assistant message and applies the most recent tab-tool
 * result so client tab state stays in sync with the agent. Three
 * helpers gate that dedup so historical results from a freshly-loaded
 * conversation don't replay as if they were a live agent mutation:
 *
 *  - ``isTabToolName`` -- which tool names count as tab-tools.
 *  - ``isTabToolResultPayload`` -- which payloads carry a tabs array.
 *  - ``findLatestTabToolCallId`` -- the most recent toolCallId in a
 *    loaded message list. Seeding the dedup ref to this id makes the
 *    watcher skip historical results so the authoritative ``/seed``
 *    tabs payload isn't overwritten by a stale snapshot from a past
 *    tool call.
 *
 * These live in their own module so they can be unit-tested without
 * pulling in the DOM-heavy renderer chain that ``ResearchView`` imports
 * (network canvases, editors, etc.).
 */

import type { ChatMessage } from "@/hooks/useResearchStream";
import type { WorkspaceTabsServerState } from "@/hooks/useWorkspaceTabs";

/** Names of agent tools that can round-trip a tabs payload.
 *  Kept in sync manually with ``backend/core/agent/workspace_tab_tools.py``
 *  and ``backend/core/agent/workspace_build_tool.py`` -- the tool names
 *  are the wire contract, so a backend rename has to land in both places. */
const TAB_TOOL_NAMES = [
  "open_workspace_tab",
  "close_workspace_tab",
  "switch_active_workspace",
  "read_workspace_state",
  "build_workspace_asset",
] as const;

type TabToolName = (typeof TAB_TOOL_NAMES)[number];

/** Type guard for a tool_result payload that carries the full tabs state. */
export function isTabToolResultPayload(result: unknown): result is {
  tabs: WorkspaceTabsServerState["tabs"];
  active_tab_id: string | null;
} {
  if (!result || typeof result !== "object") return false;
  const r = result as Record<string, unknown>;
  return Array.isArray(r.tabs);
}

export function isTabToolName(tool: string): tool is TabToolName {
  return (TAB_TOOL_NAMES as readonly string[]).includes(tool);
}

/** The app a ``run_preview`` result asks for. Only a mounted app can run, so the
 *  chat opens it instead of leaving the agent waiting for a person to do that. */
export function previewedAppId(block: {
  tool: string;
  result: unknown;
}): string | null {
  if (block.tool !== "control_app_workspace") return null;
  const command = (block.result as { command?: unknown } | null)?.command as
    | { action?: unknown; workspace_id?: unknown }
    | undefined;
  return command?.action === "run_preview" &&
    typeof command.workspace_id === "string"
    ? command.workspace_id
    : null;
}

/** Find the most recent tab-tool ``tool_result`` toolCallId across a
 *  loaded message list. Used to seed ``lastAppliedToolCallIdRef`` when
 *  a conversation is loaded so historical tab-tool results don't
 *  replay as if the agent just emitted them. Walks messages then
 *  blocks in reverse -- the first hit is the latest. */
export function findLatestTabToolCallId(
  messages: ChatMessage[],
): string | null {
  for (let mi = messages.length - 1; mi >= 0; mi--) {
    const msg = messages[mi];
    if (msg.role !== "assistant") continue;
    for (let bi = msg.blocks.length - 1; bi >= 0; bi--) {
      const block = msg.blocks[bi];
      if (block.type !== "tool_result") continue;
      if (!isTabToolName(block.tool) && !previewedAppId(block)) continue;
      if (!block.toolCallId) continue;
      return block.toolCallId;
    }
  }
  return null;
}
