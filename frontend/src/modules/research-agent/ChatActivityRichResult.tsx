import type { ActivityToolEntry } from "@/modules/agent-activity/AgentActivityTranscript";
import type { WorkspaceType } from "@/hooks/useWorkspaceTabs";

import {
  ChatActivityGoalCard,
  ChatActivityPlanCard,
} from "./ChatActivityGoalCards";
import { AppPatchDiff, type AppPatchChanges } from "./AppPatchDiff";
import { InlineChartResult, InlineTableResult } from "./inline-results";
import { RenderedPagesStrip } from "./RenderedPagesStrip";
import { GeneratedWorkflowCard } from "./GeneratedWorkflowCard";

export function renderChatActivityRichResult({
  entry,
  onExpand,
}: {
  entry: ActivityToolEntry;
  onExpand?: (type: WorkspaceType, data: Record<string, unknown>) => void;
}) {
  const result = entry.result;
  if (!result || entry.isError) return null;
  const renderHint = result.render_hint as string | undefined;
  if (entry.tool === "update_plan") {
    return <ChatActivityPlanCard input={entry.input} />;
  }
  if (entry.tool === "create_goal" || entry.tool === "update_goal") {
    return <ChatActivityGoalCard tool={entry.tool} input={entry.input} />;
  }
  // Rendered page images from a verify/render tool show inline, right where
  // the agent rendered them (no separate strip at the bottom of the message).
  const pagePreviews = Array.isArray(result.page_previews)
    ? (result.page_previews as unknown[]).filter(
        (url): url is string =>
          typeof url === "string" && url.startsWith("data:image/"),
      )
    : [];
  if (pagePreviews.length > 0) {
    return <RenderedPagesStrip pages={pagePreviews} />;
  }
  if (renderHint === "pipeline_generated_workflow") {
    return <GeneratedWorkflowCard result={result} onExpand={onExpand} />;
  }
  // An app edit shows the hunks it applied. `changes` rides on the UI half of
  // the tool result only, so this is the one place the diff exists at all --
  // the model's copy of the same result is a single line of counts.
  if (renderHint === "app_workspace_command" && result.changes) {
    const command = result.command as { workspace_name?: string } | undefined;
    return (
      <AppPatchDiff
        changes={result.changes as AppPatchChanges}
        workspaceName={command?.workspace_name}
      />
    );
  }
  // `render_hint: "network"` renders no inline preview. The graph belongs
  // in the network workspace, which the agent opens through the normal
  // `command.open_workspace` path; duplicating it inline meant shipping
  // every node and edge into the conversation stream to draw a thumbnail
  // nobody read.
  if (renderHint === "table" && Array.isArray(result.rows)) {
    return (
      <div>
        <InlineTableResult
          tool={entry.tool}
          columns={
            Array.isArray(result.columns)
              ? (result.columns as Array<string | { name: string; type?: string }>)
              : undefined
          }
          rows={result.rows as Record<string, unknown>[]}
          rowCount={
            typeof result.row_count === "number" ? result.row_count : undefined
          }
          truncated={result.truncated as boolean}
        />
      </div>
    );
  }
  if (renderHint === "chart" && result.spec) {
    return (
      <div>
        <InlineChartResult
          tool={entry.tool}
          spec={result.spec as Record<string, unknown>}
        />
      </div>
    );
  }
  return null;
}
