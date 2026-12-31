import type { ChatAttachmentView } from "@/modules/research-agent/ChatAttachmentCard";
import type { StreamErrorKind } from "@/modules/research-agent/streamErrorModel";
import type { AssetKind } from "@/modules/workspace/api";

export interface ClaimCitationSource {
  edge_id: string;
  kind: AssetKind;
  id: string;
  locator?: Record<string, unknown> | null;
  label?: string | null;
  edge_type: string;
}

export interface ClaimCitation {
  claim_id: string;
  text: string;
  range: { start: number; end: number };
  sources: ClaimCitationSource[];
}

/** A source the run consulted, for the "view all sources" list. The full set
 *  (beyond the per-claim citation cap) the agent drew on this turn. */
export interface CitedSourceRef {
  kind: AssetKind;
  id: string;
  locator?: Record<string, unknown> | null;
  label?: string | null;
}

export type ContentBlock =
  | {
      type: "text";
      text: string;
      claimCitations?: ClaimCitation[];
      allSources?: CitedSourceRef[];
    }
  | { type: "thinking"; text: string }
  | {
      type: "goal_status";
      objective: string;
      status: string;
      progress: string | null;
      tokensUsed: number;
      tokenBudget: number | null;
      continuationCount: number;
    }
  | {
      type: "tool_start";
      tool: string;
      input: Record<string, unknown>;
      toolCallId: string;
    }
  | {
      type: "tool_result";
      tool: string;
      result: Record<string, unknown>;
      toolCallId: string;
      isError: boolean;
      autoApply?: boolean;
    }
  | {
      type: "error";
      message: string;
      detail: string | null;
      kind: StreamErrorKind;
      /** Only live rate-limit errors arm the auto-retry countdown;
       *  errors replayed from history never auto-retry. */
      autoRetry: boolean;
    }
  /** Live-only phase marker (thinking / compacting / waiting for the AI service). Pruned when superseded
   *  by real output; never persisted or rendered in the transcript. */
  | { type: "phase"; phase: "thinking" | "compacting" | "waiting" }
  /** Live-only: the model is streaming a tool call's argument payload —
   *  the tool is known but not yet executing. ``chars`` grows as the
   *  payload streams so big writes visibly make progress. */
  | { type: "tool_pending"; tool: string; toolCallId: string; chars: number }
  /** Context compaction record: rendered as a quiet system chip so long
   *  pauses have a visible explanation. */
  | {
      type: "compact";
      beforeTokens: number | null;
      afterTokens: number | null;
    }
  /** The agent is blocked waiting for permission to make a change.
   *
   *  Kept in the transcript after it resolves rather than pruned: what
   *  the operator approved, and what they were shown when they approved
   *  it, is the audit trail for the write that followed. `decision` is
   *  null only while the prompt is still live. */
  | {
      type: "approval";
      requestId: string;
      tool: string;
      summary: string;
      subject: string;
      details: { label: string; value: string }[];
      reversible: boolean;
      decision: ApprovalDecision | null;
    };

/** Records the operator's answer to a pending approval prompt. Rejects
 *  when the prompt is gone (expired, or its run ended), which the card
 *  surfaces rather than pretending the answer landed. */
export type ApprovalDecider = (
  requestId: string,
  decision: "approve_once" | "approve_session" | "deny",
) => Promise<void>;

/** How an approval prompt was settled. `timeout` is server-issued when
 *  nobody answered before the wait expired. */
export type ApprovalDecision =
  | "approve_once" | "approve_session" | "deny" | "timeout" | "abandoned" | "unavailable";

/** Lifecycle of a mid-run steering interjection: "sent" once the steer
 *  endpoint accepts it, "delivered" when the running loop drains it and
 *  emits ``steering_received``. History replays load as "delivered". */
export type SteeringState = "sent" | "delivered";

export interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  blocks: ContentBlock[];
  attachments?: ChatAttachmentView[];
  steering?: SteeringState;
  /** Replay-only: where steering interjections landed inside this turn, as
   *  indices into ``blocks``. The transcript builder uses it to split the turn
   *  the way the live pump does, then drops it -- it never reaches the
   *  renderer, and live messages never carry it. */
  steeringSplits?: { at: number; text: string }[];
  /** A question the server refused before saving it (see
   *  ``settleRefusedTurn``). Retrying it resends the text. */
  unsent?: boolean;
}
