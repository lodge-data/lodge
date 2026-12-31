import { requestResearchStream } from "@/hooks/researchStreamRequest";
import { defineSourceText } from "@/lib/i18n";
import { materializeComposerAttachmentBatch } from "@/modules/research-agent/composerAttachmentUpload";
import { fileToAttachment } from "@/modules/research-agent/ResearchViewModel";
import { streamStartError } from "@/modules/research-agent/streamErrorModel";
import { createWorkspaceConversationOnce } from "@/modules/research-agent/workspaceTabRequests";

/** Starts an ordinary chat with the AI inside Lodge and returns its id once
 * Lodge has the message. The run goes on by itself, so the chat page can open
 * and follow it. */
export async function startLodgeBuild(
  projectId: string,
  request: string,
  files: File[],
): Promise<string> {
  const { id } = await createWorkspaceConversationOnce(projectId, true);
  const { attachments, failed } = await materializeComposerAttachmentBatch({
    attachments: files.map(fileToAttachment),
    projectId,
    conversationId: id,
    updateAttachment: () => undefined,
  });
  if (failed) throw new Error(defineSourceText("That file could not be added. Try again."));
  const response = await requestResearchStream(
    request,
    projectId,
    id,
    {
      attachmentAssetIds: attachments
        .map((attachment) => attachment.asset?.id)
        .filter((value): value is string => Boolean(value)),
    },
    new AbortController().signal,
  );
  if (!response.ok || !response.body) throw await streamStartError(response);
  // Its first words mean the run is going; the chat page reads the rest.
  const reader = response.body.getReader();
  await reader.read();
  void reader.cancel().catch(() => undefined);
  return id;
}
