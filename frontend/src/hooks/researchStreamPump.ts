import { followChat } from "@/modules/research-agent/begunChat";
import { defineSourceText } from "@/lib/i18n";
import type { Dispatch, SetStateAction } from "react";

import {
  classifyStreamError,
  interruptedTurnMessage,
  type StreamErrorKind,
} from "@/modules/research-agent/streamErrorModel";
import {
  appendStreamTextDelta,
  reconcileStreamTextFinal,
  type ActiveTextBlock,
} from "@/modules/research-agent/streamTextModel";
import { createClientId } from "@/lib/clientId";
import { goalStatusBlock } from "@/modules/research-agent/goalViewModel";

import type {
  ApprovalDecision,
  ChatMessage,
  ClaimCitation,
  CitedSourceRef,
  ContentBlock,
} from "./useResearchStream";

/** Mutable state threaded through the SSE pump. The pump is shared by
 *  the POST /stream path (a fresh run) and the GET attach path (tailing
 *  a run that survived a reload), so the fields it reassigns mid-stream
 *  -- the assistant id after the DB-id swap, the optimistic user id, the
 *  live blocks -- live here rather than in either caller's closure. */
export interface ResearchStreamContext {
  currentAssistantId: string;
  optimisticUserId: string | null;
  blocks: ContentBlock[];
  activeTextBlock: ActiveTextBlock | null;
  setMessages: Dispatch<SetStateAction<ChatMessage[]>>;
  setConversationId: (id: string) => void;
  setStreamEndReason: (reason: string) => void;
  deliverSteering: (
    messages: ChatMessage[],
    args: { text: string; assistantId: string },
  ) => ChatMessage[];
  continuationPending?: boolean;
  /** Set by the run's closing ``done`` event. */
  finished?: boolean;
}

/** A run's stream closed before its closing ``done`` event: the server or a
 *  proxy in between went away mid-run. Callers reconnect to the run. */
export class StreamClosedEarlyError extends Error {
  constructor() {
    super("Connection closed before the run finished");
    this.name = "StreamClosedEarlyError";
  }
}

/** Lodge writes to an open stream every few seconds even when a run is quiet,
 *  so silence this long means the connection is gone and nothing said so. */
export const SILENT_STREAM_MS = 30_000;

async function readOrGiveUp(reader: ReadableStreamDefaultReader<Uint8Array>) {
  let timer: ReturnType<typeof globalThis.setTimeout> | undefined;
  const silence = new Promise<never>((_resolve, reject) => {
    timer = globalThis.setTimeout(
      () => reject(new StreamClosedEarlyError()),
      SILENT_STREAM_MS,
    );
  });
  try {
    return await Promise.race([reader.read(), silence]);
  } catch (error) {
    void reader.cancel().catch(() => undefined);
    throw error;
  } finally {
    globalThis.clearTimeout(timer);
  }
}

/** Drop live-only progress markers (phase / tool_pending) from the tail of
 *  the block list. Called whenever real output arrives — the marker's job is
 *  done the moment there is something concrete to show. */
function pruneTransientBlocks(blocks: ContentBlock[]): void {
  while (blocks.length > 0) {
    const last = blocks[blocks.length - 1];
    if (last.type === "phase" || last.type === "tool_pending") {
      blocks.pop();
    } else {
      break;
    }
  }
}

/** Tools whose successful completion mutates workspace state the operator is
 *  likely looking at. Fires a window event so open workspace panes refresh
 *  without waiting for a manual reload. */
const WORKSPACE_MUTATION_TOOL_PREFIXES = [
  "control_",
  "build_",
  "materialize_",
  "create_",
  "update_",
];

/** The fact-writing tools (ontology_write, data_write, ...) also mutate
 *  state the runtime panes display (runtime objects ARE ontology entities),
 *  so they refresh panes too. */
function isWorkspaceMutationTool(tool: string): boolean {
  return (
    WORKSPACE_MUTATION_TOOL_PREFIXES.some((p) => tool.startsWith(p)) ||
    tool.endsWith("_write")
  );
}

export const AGENT_WORKSPACE_MUTATION_EVENT = "lodge:agent-workspace-mutation";
export const AGENT_BRANCH_CHECKOUT_EVENT = "lodge:agent-branch-checkout";

function notifyWorkspaceMutation(tool: string): void {
  if (typeof window === "undefined") return;
  if (!isWorkspaceMutationTool(tool)) return;
  window.dispatchEvent(
    new CustomEvent(AGENT_WORKSPACE_MUTATION_EVENT, { detail: { tool } }),
  );
}

/** Branch switches this page already followed. Attaching to a run replays it
 *  from its start, and following a switch remounts the chat, which attaches
 *  again. Following a replayed switch a second time would never end. */
const followedCheckouts = new Set<string>();

function notifyBranchCheckout(
  tool: string,
  toolCallId: unknown,
  result: Record<string, unknown>,
): void {
  if (
    typeof window === "undefined" ||
    !["control_project_branch", "execute_shell"].includes(tool)
  )
    return;
  const branch =
    result.branch && typeof result.branch === "object"
      ? (result.branch as Record<string, unknown>)
      : null;
  if (
    result.checked_out !== true ||
    typeof result.project_id !== "string" ||
    !result.project_id ||
    typeof result.conversation_id !== "string" ||
    !result.conversation_id ||
    !branch
  ) {
    return;
  }
  const isMain = branch.id === null && branch.is_main === true;
  if (!isMain && (typeof branch.id !== "string" || !branch.id)) return;
  if (typeof toolCallId === "string" && toolCallId) {
    const followed = `${result.conversation_id}:${toolCallId}`;
    if (followedCheckouts.has(followed)) return;
    followedCheckouts.add(followed);
  }
  followChat(result.conversation_id);
  window.dispatchEvent(
    new CustomEvent(AGENT_BRANCH_CHECKOUT_EVENT, {
      detail: {
        projectId: result.project_id,
        environmentId: isMain ? null : branch.id,
        conversationId: result.conversation_id,
      },
    }),
  );
}

/** Drive the SSE reader and apply each event to the shared context.
 *  Identical event handling whether the run was just started or
 *  reattached after a reload. */
export async function pumpResearchStream(
  body: ReadableStream<Uint8Array>,
  ctx: ResearchStreamContext,
): Promise<void> {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  // Kept between reads: a large event arrives in pieces, with its name in one
  // and the end of its data in another.
  let eventType = "";

  const flush = () => {
    ctx.setMessages((prev) =>
      prev.map((m) =>
        m.id === ctx.currentAssistantId ? { ...m, blocks: [...ctx.blocks] } : m,
      ),
    );
  };

  while (true) {
    const { done, value } = await readOrGiveUp(reader);
    if (done) {
      if (!ctx.finished) throw new StreamClosedEarlyError();
      return;
    }

    buffer += decoder.decode(value, { stream: true });
    const lines = buffer.split("\n");
    buffer = lines.pop() || "";

    for (const line of lines) {
      if (line.startsWith("event: ")) {
        eventType = line.slice(7).trim();
      } else if (line.startsWith("data: ") && eventType) {
        try {
          const data = JSON.parse(line.slice(6));
          applyStreamEvent(eventType, data, ctx, flush);
        } catch {
          // Ignore malformed JSON
        }
        eventType = "";
      }
    }
  }
}

function applyStreamEvent(
  eventType: string,
  data: Record<string, unknown>,
  ctx: ResearchStreamContext,
  flush: () => void,
): void {
  if (eventType === "conversation") {
    if (typeof data.conversation_id === "string") {
      ctx.setConversationId(data.conversation_id);
    }
  } else if (eventType === "user_message") {
    const dbId = typeof data.id === "string" ? data.id : null;
    if (dbId && ctx.optimisticUserId) {
      const optimistic = ctx.optimisticUserId;
      ctx.setMessages((prev) =>
        prev.map((m) => (m.id === optimistic ? { ...m, id: dbId } : m)),
      );
      ctx.optimisticUserId = null;
    }
  } else if (eventType === "assistant_message") {
    const dbId = typeof data.id === "string" ? data.id : null;
    if (dbId) {
      const previousId = ctx.currentAssistantId;
      ctx.currentAssistantId = dbId;
      ctx.setMessages((prev) => {
        // Reattach can race the conversation loader, which may already
        // hold the persisted message under this DB id. Drop our live
        // placeholder rather than create a duplicate key in that case.
        if (
          previousId !== dbId &&
          prev.some((m) => m.id === dbId) &&
          prev.some((m) => m.id === previousId)
        ) {
          return prev.filter((m) => m.id !== previousId);
        }
        return prev.map((m) => (m.id === previousId ? { ...m, id: dbId } : m));
      });
    }
  } else if (eventType === "text_delta") {
    const rawText = typeof data.text === "string" ? data.text : "";
    pruneTransientBlocks(ctx.blocks);
    ctx.activeTextBlock = appendStreamTextDelta(
      ctx.blocks,
      ctx.activeTextBlock,
      rawText,
    );
    flush();
  } else if (eventType === "agent_phase") {
    const phase =
      data.phase === "compacting" || data.phase === "waiting"
        ? data.phase
        : "thinking";
    pruneTransientBlocks(ctx.blocks);
    ctx.blocks.push({ type: "phase", phase });
    flush();
  } else if (eventType === "tool_pending") {
    pruneTransientBlocks(ctx.blocks);
    ctx.blocks.push({
      type: "tool_pending",
      tool: String(data.tool ?? ""),
      toolCallId:
        typeof data.tool_call_id === "string" ? data.tool_call_id : "",
      chars: 0,
    });
    flush();
  } else if (eventType === "tool_drafting") {
    const last = ctx.blocks[ctx.blocks.length - 1];
    if (last && last.type === "tool_pending") {
      last.chars = typeof data.chars === "number" ? data.chars : last.chars;
      if (typeof data.tool === "string" && data.tool) last.tool = data.tool;
      flush();
    } else if (typeof data.tool === "string" && data.tool) {
      // A late narration flush can prune the pending marker mid-draft;
      // re-establish it so a minutes-long payload keeps showing progress.
      ctx.blocks.push({
        type: "tool_pending",
        tool: data.tool,
        toolCallId: "",
        chars: typeof data.chars === "number" ? data.chars : 0,
      });
      flush();
    }
  } else if (eventType === "compact") {
    pruneTransientBlocks(ctx.blocks);
    ctx.blocks.push({
      type: "compact",
      beforeTokens:
        typeof data.before_tokens === "number" ? data.before_tokens : null,
      afterTokens:
        typeof data.after_tokens === "number" ? data.after_tokens : null,
    });
    flush();
  } else if (eventType === "goal_update" || eventType === "goal_progress") {
    const goal =
      data.goal && typeof data.goal === "object"
        ? (data.goal as Record<string, unknown>)
        : null;
    if (goal) {
      pruneTransientBlocks(ctx.blocks);
      const latestGoalIndex = ctx.blocks.findLastIndex(
        (block) => block.type === "goal_status",
      );
      const block = goalStatusBlock(goal);
      if (latestGoalIndex >= 0) ctx.blocks[latestGoalIndex] = block;
      else ctx.blocks.push(block);
      flush();
    }
  } else if (eventType === "heartbeat") {
    // Liveness ping only — its arrival proves the run is alive; nothing to
    // render.
  } else if (eventType === "text_final") {
    pruneTransientBlocks(ctx.blocks);
    const finalText = typeof data.text === "string" ? data.text : "";
    reconcileStreamTextFinal(ctx.blocks, ctx.activeTextBlock, finalText);
    ctx.activeTextBlock = null;
    flush();
  } else if (eventType === "tool_start") {
    ctx.activeTextBlock = null;
    pruneTransientBlocks(ctx.blocks);
    ctx.blocks.push({
      type: "tool_start",
      tool: String(data.tool ?? ""),
      input: (data.input as Record<string, unknown>) || {},
      toolCallId:
        typeof data.tool_call_id === "string" ? data.tool_call_id : "",
    });
    flush();
  } else if (eventType === "tool_result") {
    ctx.activeTextBlock = null;
    pruneTransientBlocks(ctx.blocks);
    const resultTool = String(data.tool ?? "");
    const resultIsError = Boolean(data.is_error);
    const result = (data.result as Record<string, unknown> | undefined) || {};
    ctx.blocks.push({
      type: "tool_result",
      tool: resultTool,
      result,
      toolCallId:
        typeof data.tool_call_id === "string" ? data.tool_call_id : "",
      isError: resultIsError,
      autoApply: true,
    });
    if (!resultIsError) {
      notifyBranchCheckout(resultTool, data.tool_call_id, result);
      notifyWorkspaceMutation(resultTool);
    }
    flush();
  } else if (eventType === "approval_request") {
    ctx.activeTextBlock = null;
    pruneTransientBlocks(ctx.blocks);
    const requestId =
      typeof data.request_id === "string" ? data.request_id : "";
    if (
      requestId &&
      ctx.blocks.some(
        (block) => block.type === "approval" && block.requestId === requestId,
      )
    ) {
      return;
    }
    const preview =
      data.preview && typeof data.preview === "object"
        ? (data.preview as Record<string, unknown>)
        : data;
    ctx.blocks.push({
      type: "approval",
      requestId,
      tool: String(data.tool ?? ""),
      summary: String(preview.summary ?? data.reason ?? "Approve this change?"),
      subject: String(preview.subject ?? data.subject ?? ""),
      details: Array.isArray(preview.details)
        ? (preview.details as { label: string; value: string }[])
        : [],
      reversible: preview.reversible !== false,
      decision: null,
    });
    flush();
  } else if (eventType === "approval_resolved") {
    // Settle the card in place rather than removing it: the prompt and
    // the answer together are the audit trail for the write that follows.
    const requestId =
      typeof data.request_id === "string" ? data.request_id : "";
    const pending = ctx.blocks.findLast(
      (block) => block.type === "approval" && block.requestId === requestId,
    );
    if (pending && pending.type === "approval") {
      pending.decision = (data.decision as ApprovalDecision) ?? "deny";
      flush();
    }
  } else if (eventType === "steering_received") {
    // The loop has taken the interjection in. Close the bubble it was aimed
    // at and open a fresh one beneath it, so what the agent says next lands
    // below the operator's message instead of above it.
    const steeringText = typeof data.text === "string" ? data.text : "";
    const nextAssistantId = createClientId();
    ctx.setMessages((prev) =>
      ctx.deliverSteering(prev, {
        text: steeringText,
        assistantId: nextAssistantId,
      }),
    );
    ctx.currentAssistantId = nextAssistantId;
    ctx.blocks = [];
    ctx.activeTextBlock = null;
  } else if (eventType === "claim_citations") {
    const claims = Array.isArray(data.claims)
      ? (data.claims as ClaimCitation[])
      : [];
    const allSources = Array.isArray(data.all_sources)
      ? (data.all_sources as CitedSourceRef[])
      : [];
    if (claims.length > 0) {
      const lastText = [...ctx.blocks]
        .reverse()
        .find(
          (block): block is Extract<ContentBlock, { type: "text" }> =>
            block.type === "text",
        );
      if (lastText) {
        lastText.claimCitations = claims;
        if (allSources.length > 0) lastText.allSources = allSources;
      }
      flush();
    }
  } else if (eventType === "warning") {
    ctx.activeTextBlock = null;
    const message =
      typeof data.message === "string"
        ? data.message
        : defineSourceText("A research capability is not configured.");
    ctx.blocks.push({
      type: "text",
      text: defineSourceText("**Warning:** {value0}", { value0: message }),
    });
    flush();
  } else if (eventType === "error") {
    ctx.activeTextBlock = null;
    pruneTransientBlocks(ctx.blocks);
    const message =
      typeof data.message === "string" && data.message
        ? data.message
        : defineSourceText("Unknown error");
    const detail =
      typeof data.detail === "string" && data.detail ? data.detail : null;
    const kind: StreamErrorKind = classifyStreamError(message, detail, data.code);
    ctx.blocks.push({
      type: "error",
      // A run cut off mid-turn reads the same live as after a reload.
      message: kind === "interrupted" ? interruptedTurnMessage() : message,
      detail,
      kind,
      autoRetry: kind === "rate_limit",
    });
    flush();
  } else if (eventType === "done") {
    ctx.finished = true;
    const continuationPending =
      data.checkpointed === true || data.goal_continues === true;
    if (continuationPending) ctx.continuationPending = true;
    ctx.setStreamEndReason(
      continuationPending
        ? "continuing"
        : typeof data.reason === "string"
          ? data.reason
          : "completed",
    );
  }
}
