import { apiFetch } from "@/api/client";

/**
 * Answering an approval prompt the running agent is blocked on.
 *
 * Deliberately propagates failures instead of swallowing them the way
 * steering does. A dropped steer degrades to "queued and resent"; a
 * dropped approval leaves the agent waiting while the operator believes
 * they answered, so the card has to be able to say the click did not
 * land.
 */

export type ApprovalChoice = "approve_once" | "approve_session" | "deny";

interface ApprovalDecisionResponse {
  status: "recorded";
  request_id: string;
}

export interface PendingApproval {
  request_id: string;
  kind: string;
  subject: string;
  reason: string;
  created_at: string;
  /** The rendered prompt, so a reconnecting client rebuilds the full card
   *  rather than asking the operator to approve a change they cannot see. */
  tool: string;
  details: { label: string; value: string }[];
  reversible: boolean;
}

export async function decideApproval(
  conversationId: string,
  requestId: string,
  decision: ApprovalChoice,
): Promise<void> {
  await apiFetch<ApprovalDecisionResponse>(
    `/research/conversations/${conversationId}/approvals/${requestId}`,
    {
      method: "POST",
      body: JSON.stringify({ decision }),
    },
  );
}

/**
 * Prompts the conversation is still blocked on.
 *
 * Used after a reload: the prompt arrived as a stream event the new page
 * never saw, so without this the run looks hung with no way to unblock
 * it.
 */
export async function fetchPendingApprovals(
  conversationId: string,
): Promise<PendingApproval[]> {
  return apiFetch<PendingApproval[]>(
    `/research/conversations/${conversationId}/approvals`,
  );
}
