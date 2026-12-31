import { apiFetchStream, getApiEnvironmentContext } from "@/api/client";
import type { ChatAttachmentView } from "@/modules/research-agent/ChatAttachmentCard";
import { readAgentRunSettings } from "@/modules/research-agent/useAgentRunSettings";

export interface StartResearchOptions {
  displayText?: string;
  suppressUserMessage?: boolean;
  resumeCheckpoint?: boolean;
  // Used for new conversations and for immediate existing-conversation
  // flips when the UI has optimistically changed mode and the user
  // submits before the standalone PATCH round-trip settles.
  attachments?: ChatAttachmentView[];
  attachmentAssetIds?: string[];
  /** Keep the message to send once the conversation's live run ends. Called
   *  when a run was already going and could not take the message itself. */
  queueForLater?: () => void;
}

/** Between tries while the branch the page is on is merging. */
export const HELD_BRANCH_RETRY_MS = 2_000;
/** A merge that has not let go by now is reported on the message. */
export const HELD_BRANCH_LIMIT_MS = 10 * 60_000;

/** The branch is being merged or moved, so nothing can start on it yet. */
export async function isHeldBranch(response: Response): Promise<boolean> {
  if (response.status !== 409) return false;
  const body: unknown = await response.clone().json().catch(() => null);
  return (body as { code?: unknown } | null)?.code === "branch_not_active";
}

/** Ask the server to start a turn; the response is its event stream. */
export function requestResearchStream(
  question: string,
  projectId: string,
  conversationId: string | null,
  options: StartResearchOptions | undefined,
  signal: AbortSignal,
): Promise<Response> {
  const runSettings = readAgentRunSettings();
  return apiFetchStream("/research/stream", {
    method: "POST",
    body: JSON.stringify({
      question,
      project_id: projectId,
      conversation_id: conversationId,
      hidden_user_message: options?.suppressUserMessage === true,
      resume_checkpoint: options?.resumeCheckpoint === true,
      attachment_asset_ids: options?.attachmentAssetIds ?? [],
      permission_mode: runSettings.permissionMode,
      model_id: runSettings.modelId,
      time_zone: Intl.DateTimeFormat().resolvedOptions().timeZone,
      project_branch_id: getApiEnvironmentContext()?.environmentId,
    }),
    signal,
  });
}
