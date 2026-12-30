import type { ChatMessage, ContentBlock } from "@/hooks/useResearchStream";
import { createClientId } from "@/lib/clientId";
import type { AgentProjectAsset } from "./conversationAssetsApi";
import type { ChatAttachmentView } from "./ChatAttachmentCard";
import { goalStatusBlock } from "./goalViewModel";
import { applyApprovalHistoryEvent } from "./approvalHistory";
import { PANEL_ANIMATION_CLASS, PANEL_ANIMATION_MS } from "./researchViewConstants";
import { classifyStreamError, interruptedTurnMessage } from "./streamErrorModel";
import { stripWorkspaceContext } from "./workspaceContext";
export { formatWorkspaceContextBlock, stripWorkspaceContext } from "./workspaceContext";
export { extractWorkspaceId, typeToKind, workspaceKindFromUrl } from "./workspaceIdentity";

export { CHAT_SLASH_COMMANDS } from "./goalViewModel";

import type { APIMessage } from "./researchMessageTypes";
export type { APIMessage } from "./researchMessageTypes";

export type QueuedPrompt = {
  id: string;
  conversationId: string;
  question: string;
  displayText: string;
  attachments: ChatAttachmentView[];
};

export type ComposerAttachment = ChatAttachmentView & {
  file: File;
  /** Persisted after blob upload so a failed promotion can be retried without
   * creating another stored file. */
  uploadedFile?: FileUploadResponse;
};

export interface ResearchCapabilities {
  agent_configured: boolean;
  agent_detail: string | null;
  embeddings_configured: boolean;
  embeddings_detail: string | null;
  /** Set when the workspace must connect its own AI before chatting. */
  ai_settings_path?: string | null;
}

export interface ConversationForWorkspaceTabs {
  id: string;
  project_id: string;
  title: string | null;
}

export type DocumentUploadResponse = {
  filename: string;
  status: string;
  asset_kind?: "document" | "file";
  document_id: string | null;
  file_id?: string | null;
  chunk_count: number;
  error?: string | null;
  /** Set when processing was deferred to a background ingestion job
   * (heavy files): the document exists with processing_status
   * "pending" and the worker fills in chunks/embeddings. */
  job_id?: string | null;
};

export type FileUploadResponse = {
  id: string;
  name: string;
  filename: string;
  content_type: string;
  size_bytes: number;
  project_id: string | null;
  extra_metadata: Record<string, unknown> | null;
  has_blob: boolean;
};

const panelAnimationTimers = new WeakMap<HTMLElement, ReturnType<typeof setTimeout>>();

/** Let the next layout change to ``group`` slide instead of jump.
 *
 * Skipped when the document is not visible: the slide is a CSS transition,
 * and a document that renders no frames (background tab, occluded window)
 * never advances it, so the pane would sit at the width the transition
 * started from, with a sandboxed app frame inside it stuck at that size. */
export function flagPanelAnimation(
  group: HTMLElement | null | undefined,
): ReturnType<typeof setTimeout> | null {
  if (!group || document.visibilityState !== "visible") return null;
  clearTimeout(panelAnimationTimers.get(group));
  group.classList.add(PANEL_ANIMATION_CLASS);
  const timer = setTimeout(() => {
    panelAnimationTimers.delete(group);
    group.classList.remove(PANEL_ANIMATION_CLASS);
    group.style.removeProperty("--sliding-chat-width");
    group.style.removeProperty("--sliding-workspace-width");
  }, PANEL_ANIMATION_MS);
  panelAnimationTimers.set(group, timer);
  return timer;
}

export function parseConversationLocatorFromUrl(): Record<
  string,
  unknown
> | null {
  if (typeof window === "undefined") return null;
  const search = new URLSearchParams(window.location.search);
  const hash = new URLSearchParams(
    window.location.hash.startsWith("#")
      ? window.location.hash.slice(1)
      : window.location.hash,
  );
  const raw = hash.get("locator") ?? search.get("locator");
  if (!raw) return null;
  try {
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === "object"
      ? (parsed as Record<string, unknown>)
      : null;
  } catch {
    return null;
  }
}

export function readLocatorString(
  locator: Record<string, unknown> | null,
  key: string,
): string | null {
  const value = locator?.[key];
  return typeof value === "string" && value.length > 0 ? value : null;
}

export function cssEscape(value: string): string {
  if (typeof CSS !== "undefined" && typeof CSS.escape === "function") {
    return CSS.escape(value);
  }
  return value.replace(/["\\]/g, "\\$&");
}

export function fileToAttachment(file: File): ComposerAttachment {
  return {
    id: createClientId(),
    file,
    displayName: file.name,
    mimeType: file.type || "application/octet-stream",
    sizeBytes: file.size,
    status: "pending",
    previewUrl: file.type.startsWith("image/")
      ? URL.createObjectURL(file)
      : null,
  };
}

export function revokeAttachmentPreview(attachment: ChatAttachmentView) {
  if (attachment.previewUrl?.startsWith("blob:")) {
    URL.revokeObjectURL(attachment.previewUrl);
  }
}

export function assetToAttachment(
  asset: AgentProjectAsset,
): ChatAttachmentView {
  const metadata = asset.metadata_json ?? {};
  const mimeType =
    typeof metadata.mime_type === "string" ? metadata.mime_type : null;
  const sizeBytes =
    typeof metadata.size_bytes === "number" ? metadata.size_bytes : null;
  return {
    id: asset.id,
    displayName: asset.display_name,
    mimeType,
    sizeBytes,
    status:
      typeof metadata.upload_error === "string" && metadata.upload_error
        ? "error"
        : "attached",
    error:
      typeof metadata.upload_error === "string" ? metadata.upload_error : null,
    asset,
  };
}

export function attachmentViewsFromMetadata(
  raw: unknown,
): ChatAttachmentView[] {
  if (!Array.isArray(raw)) return [];
  return raw
    .map((item): ChatAttachmentView | null => {
      if (!item || typeof item !== "object") return null;
      const record = item as Record<string, unknown>;
      const displayName =
        stringField(record.display_name) ?? stringField(record.displayName);
      const assetId = stringField(record.asset_id);
      const assetKind = stringField(record.asset_kind);
      const id = stringField(record.id) ?? assetId ?? createClientId();
      if (!displayName) return null;
      const metadata = objectField(record.metadata_json);
      const asset =
        assetId && assetKind
          ? ({
              id,
              project_id: "",
              conversation_id: null,
              asset_kind: assetKind,
              asset_id: assetId,
              display_name: displayName,
              summary: stringField(record.summary),
              metadata_json: metadata,
            } satisfies AgentProjectAsset)
          : null;
      return {
        id,
        displayName,
        mimeType: stringField(metadata.mime_type),
        sizeBytes:
          typeof metadata.size_bytes === "number" ? metadata.size_bytes : null,
        status: "attached",
        asset,
      };
    })
    .filter((item): item is ChatAttachmentView => item !== null);
}

export function chatMessagesFromApiMessages(
  messages: APIMessage[],
): ChatMessage[] {
  type VisibleMessage = APIMessage & { role: "user" | "assistant" };
  const visibleMessages = messages.filter(
    (message): message is VisibleMessage =>
      message.role !== "system" && !message.metadata_json?.hidden,
  );
  const built = visibleMessages.map((message) => apiMessageToChatMessage(message));
  // A steering interjection is persisted twice over: as its own user row, and
  // as a `steering_received` event inside the turn that absorbed it. The event
  // is the one that knows *where* in the turn it landed, so the turn is split
  // around it and the standalone row is dropped -- otherwise the same message
  // renders in two places, once mid-turn and once at the end.
  const inlined = new Map<string, number>();
  for (const built_message of built) {
    for (const split of built_message.steeringSplits ?? []) {
      inlined.set(split.text, (inlined.get(split.text) ?? 0) + 1);
    }
  }
  const rendered: ChatMessage[] = [];
  for (const message of built) {
    if (message.role === "user" && message.steering) {
      const text = message.blocks[0]?.type === "text" ? message.blocks[0].text : "";
      const remaining = inlined.get(text) ?? 0;
      if (remaining > 0) {
        // Represented inside a turn already. A steer the run died before
        // reading has no event, so its row survives and stays visible.
        inlined.set(text, remaining - 1);
        continue;
      }
    }
    rendered.push(...splitTurnAtSteering(message));
  }
  // Messages sent to a running turn are saved after it, so it is not always last.
  markInterruptedTurn(
    rendered,
    visibleMessages.findLast((message) => !message.metadata_json?.steering),
  );
  return rendered;
}

/** The server returns a trailing turn still flagged in progress only once its
 *  run is gone (a live run is rendered by its own stream instead), so that turn
 *  was cut off: say so, and let Retry resume it from its checkpoint. */
function markInterruptedTurn(rendered: ChatMessage[], last: APIMessage | undefined) {
  if (last?.role !== "assistant" || !last.metadata_json?.turn_in_progress) return;
  const turn = rendered.findLast((message) => message.role === "assistant");
  if (turn?.role !== "assistant") return;
  if (turn.blocks.some((block) => block.type === "error")) return;
  turn.blocks = [
    ...turn.blocks,
    {
      type: "error",
      message: interruptedTurnMessage(),
      detail: null,
      kind: "interrupted",
      autoRetry: false,
    },
  ];
}

/** Break one assistant turn into the parts either side of its interjections.
 *
 *  Live, the pump closes the bubble and opens a new one the moment the loop
 *  takes a steer in. Replaying the same turn has to produce the same shape,
 *  or the operator's message moves the first time they refresh.
 */
function splitTurnAtSteering(message: ChatMessage): ChatMessage[] {
  const { steeringSplits: splits = [], ...base } = message;
  if (splits.length === 0) return [base];
  const parts: ChatMessage[] = [];
  let cursor = 0;
  splits.forEach((split, index) => {
    parts.push({
      ...base,
      id: index === 0 ? base.id : `${base.id}-part-${index}`,
      blocks: base.blocks.slice(cursor, split.at),
    });
    parts.push({
      id: `${base.id}-steer-${index}`,
      role: "user",
      blocks: [{ type: "text", text: split.text }],
      steering: "delivered",
    });
    cursor = split.at;
  });
  parts.push({
    ...base,
    id: `${base.id}-part-${splits.length}`,
    blocks: base.blocks.slice(cursor),
  });
  // A turn steered on its very last block leaves an empty tail; an empty
  // bubble is noise, not information.
  return parts.filter(
    (part) => part.role !== "assistant" || part.blocks.length > 0,
  );
}

function apiMessageToChatMessage(
  message: APIMessage & { role: "user" | "assistant" },
): ChatMessage {
  const attachClaimCitations = (blocks: ContentBlock[]) => {
    const citations = message.metadata_json?.claim_citations;
    if (!citations?.length) return blocks;
    const allSources = message.metadata_json?.claim_all_sources;
    for (let i = blocks.length - 1; i >= 0; i -= 1) {
      const block = blocks[i];
      if (block.type === "text") {
        block.claimCitations = citations;
        if (allSources?.length) block.allSources = allSources;
        break;
      }
    }
    return blocks;
  };

  if (message.role === "user") {
    return {
      id: message.id,
      role: message.role,
      blocks: [{ type: "text", text: stripWorkspaceContext(message.content) }],
      attachments: attachmentViewsFromMetadata(
        message.metadata_json?.attachments,
      ),
      // Steering rows only persist after the steer endpoint accepted
      // them, so history replays render as delivered.
      ...(message.metadata_json?.steering
        ? { steering: "delivered" as const }
        : {}),
    };
  }

  const events = message.metadata_json?.research_events;
  if (events && events.length > 0) {
    const blocks: ContentBlock[] = [];
    // Where each steering interjection reached the loop, as an index into
    // `blocks`. The live view splits the turn there so what the agent said
    // next renders below the operator's message; a reload has to land on the
    // same shape or the interjection jumps position on refresh.
    const steeringSplits: { at: number; text: string }[] = [];
    let textAccum = "";
    const flushText = () => {
      if (!textAccum) return;
      blocks.push(...splitThinkBlocks(textAccum));
      textAccum = "";
    };

    for (const event of events) {
      if (event.type === "text" && event.text) {
        textAccum += event.text;
      } else {
        flushText();
        if (applyApprovalHistoryEvent(event, blocks)) continue;
        if (event.type === "steering_received") {
          steeringSplits.push({
            at: blocks.length,
            text: typeof event.text === "string" ? event.text : "",
          });
        } else if (event.type === "tool_start" && event.tool) {
          blocks.push({
            type: "tool_start",
            tool: event.tool,
            input: event.input ?? {},
            toolCallId: event.tool_call_id ?? "",
          });
        } else if (event.type === "tool_result" && event.tool) {
          blocks.push({
            type: "tool_result",
            tool: event.tool,
            result: event.result ?? {},
            toolCallId: event.tool_call_id ?? "",
            isError: event.is_error ?? false,
            autoApply: false,
          });
        } else if (event.type === "compact") {
          const record = event as {
            before_tokens?: unknown;
            after_tokens?: unknown;
          };
          blocks.push({
            type: "compact",
            beforeTokens:
              typeof record.before_tokens === "number"
                ? record.before_tokens
                : null,
            afterTokens:
              typeof record.after_tokens === "number"
                ? record.after_tokens
                : null,
          });
        } else if (event.type === "goal_update" && event.goal) {
          const block = goalStatusBlock(event.goal);
          const existingIndex = blocks.findLastIndex(
            (candidate) => candidate.type === "goal_status",
          );
          if (existingIndex >= 0) blocks[existingIndex] = block;
          else blocks.push(block);
        } else if (event.type === "error" && event.message) {
          const detail =
            typeof event.detail === "string" && event.detail
              ? event.detail
              : null;
          blocks.push({
            type: "error",
            message: event.message,
            detail,
            kind: classifyStreamError(
              event.message,
              detail,
              (event as { code?: unknown }).code,
            ),
            // History replays never auto-retry; retry stays one-click.
            autoRetry: false,
          });
        }
      }
    }
    flushText();
    reconcilePersistedAssistantContent(blocks, message.content);
    return {
      id: message.id,
      role: message.role,
      blocks: attachClaimCitations(blocks),
      steeringSplits,
    };
  }

  return {
    id: message.id,
    role: message.role,
    blocks: attachClaimCitations(splitThinkBlocks(message.content)),
  };
}

function reconcilePersistedAssistantContent(
  blocks: ContentBlock[],
  content: string,
) {
  const canonicalBlocks = splitThinkBlocks(content);
  if (canonicalBlocks.length === 0) return;

  const lastCanonicalBlock = canonicalBlocks[canonicalBlocks.length - 1];
  if (lastCanonicalBlock.type !== "text") {
    blocks.push(...canonicalBlocks);
    return;
  }

  const lastTextIndex = findLastIndex(blocks, (block) => block.type === "text");
  if (lastTextIndex === -1) {
    blocks.push(...canonicalBlocks);
    return;
  }

  const existing = blocks[lastTextIndex];
  if (existing.type !== "text") return;
  if (existing.text.trim() === lastCanonicalBlock.text.trim()) return;

  blocks[lastTextIndex] = lastCanonicalBlock;
}

function splitThinkBlocks(raw: string): ContentBlock[] {
  const result: ContentBlock[] = [];
  const re = /<think>([\s\S]*?)<\/think>/g;
  let lastIndex = 0;
  let match;
  while ((match = re.exec(raw)) !== null) {
    const before = raw.slice(lastIndex, match.index).trim();
    if (before) result.push({ type: "text", text: before });
    const thinking = match[1].trim();
    if (thinking) result.push({ type: "thinking", text: thinking });
    lastIndex = re.lastIndex;
  }
  const after = raw.slice(lastIndex).trim();
  if (after) result.push({ type: "text", text: after });
  return result;
}

function stringField(value: unknown): string | null {
  return typeof value === "string" && value.length > 0 ? value : null;
}

function objectField(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {};
}

function findLastIndex<T>(items: T[], predicate: (item: T) => boolean): number {
  for (let i = items.length - 1; i >= 0; i -= 1) {
    if (predicate(items[i])) return i;
  }
  return -1;
}
