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
  runToCompletion?: boolean;
  goalObjective?: string;
  /** Keep the message to send once the conversation's live run ends. Called
   *  when a run was already going and could not take the message itself. */
  queueForLater?: () => void;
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
      run_to_completion: options?.runToCompletion === true,
      goal_objective: options?.goalObjective,
      permission_mode: runSettings.permissionMode,
      model_id: runSettings.modelId,
      project_branch_id: getApiEnvironmentContext()?.environmentId,
    }),
    signal,
  });
}
