import type { ClaimCitation, CitedSourceRef } from "@/hooks/useResearchStream";

export interface APIMessage {
  id: string;
  role: "user" | "assistant" | "system";
  content: string;
  metadata_json?: {
    hidden?: boolean;
    signup_prompt?: boolean;
    steering?: boolean;
    /** Still set on the trailing turn when its run ended without finishing. */
    turn_in_progress?: boolean;
    attachments?: unknown[];
    research_events?: Array<{
      type: string;
      tool?: string;
      tool_call_id?: string;
      input?: Record<string, unknown>;
      result?: Record<string, unknown>;
      is_error?: boolean;
      text?: string;
      message?: string;
      detail?: string;
      goal?: Record<string, unknown>;
      request_id?: string;
      subject?: string;
      reason?: string;
      details?: { label: string; value: string }[];
      reversible?: boolean;
      preview?: {
        summary?: string;
        subject?: string;
        details?: { label: string; value: string }[];
        reversible?: boolean;
      };
      decision?: string;
    }>;
    claim_citations?: ClaimCitation[];
    claim_all_sources?: CitedSourceRef[];
    workspace_state?: Record<string, unknown>;
  } | null;
}
