import type { ApprovalDecision, ContentBlock } from "@/hooks/useResearchStream";
import type { APIMessage } from "./researchMessageTypes";

type ResearchEvent = NonNullable<NonNullable<APIMessage["metadata_json"]>["research_events"]>[number];

const DECISIONS = new Set<ApprovalDecision>([
  "approve_once", "approve_session", "deny", "timeout", "abandoned",
]);

/** Replay the exact prompt as read-only history; live pending prompts come from the server. */
export function applyApprovalHistoryEvent(event: ResearchEvent, blocks: ContentBlock[]): boolean {
  if (event.type === "approval_request") {
    if (!event.request_id || blocks.some(
      (block) => block.type === "approval" && block.requestId === event.request_id,
    )) return true;
    blocks.push({
      type: "approval",
      requestId: event.request_id,
      tool: event.tool ?? "",
      summary: event.preview?.summary ?? event.reason ?? "Approve this change?",
      subject: event.preview?.subject ?? event.subject ?? "",
      details: event.preview?.details ?? event.details ?? [],
      reversible: (event.preview?.reversible ?? event.reversible) !== false,
      decision: "unavailable",
    });
    return true;
  }
  if (event.type === "approval_resolved") {
    const block = blocks.findLast(
      (item) => item.type === "approval" && item.requestId === event.request_id,
    );
    if (block?.type === "approval") {
      const decision = event.decision as ApprovalDecision | undefined;
      block.decision = decision && DECISIONS.has(decision) ? decision : "unavailable";
    }
    return true;
  }
  return false;
}
