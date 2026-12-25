import { createClientId } from "@/lib/clientId";
import type { ChatAttachmentView } from "./ChatAttachmentCard";
import type { QueuedPrompt } from "./ResearchViewModel";

export function queuedPromptFromText(
  text: string,
  conversationId: string,
  attachments: ChatAttachmentView[] = [],
  runToCompletion = false,
  goalObjective?: string,
): QueuedPrompt {
  return {
    id: createClientId(),
    conversationId,
    question: text,
    displayText: text,
    attachments,
    runToCompletion,
    goalObjective,
  };
}
