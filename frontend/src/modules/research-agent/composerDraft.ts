import { subscribeAuthBoundary } from "@/lib/authBoundary";
import { revokeAttachmentPreview, type ComposerAttachment } from "./ResearchViewModel";

/** What someone had typed and attached but not sent. */
export interface ComposerDraft {
  text: string;
  attachments: ComposerAttachment[];
  /** The message box had the cursor, so it should have it again. */
  focused: boolean;
}

/** Unsent messages whose chat left the screen, by conversation. The agent
 *  switching branch remounts the chat, which must not empty the message box. */
const drafts = new Map<string, ComposerDraft>();
subscribeAuthBoundary(() => {
  for (const draft of drafts.values()) draft.attachments.forEach(revokeAttachmentPreview);
  drafts.clear();
});

/** Joins what was typed before and after a remount. */
export function joinDrafts(
  earlier: ComposerDraft | undefined,
  later: ComposerDraft,
): ComposerDraft {
  if (!earlier) return later;
  const known = new Set(earlier.attachments.map((attachment) => attachment.id));
  return {
    text: earlier.text + later.text,
    attachments: [
      ...earlier.attachments,
      ...later.attachments.filter((attachment) => !known.has(attachment.id)),
    ],
    focused: earlier.focused || later.focused,
  };
}

export function keepComposerDraft(conversationId: string, draft: ComposerDraft): void {
  if (!draft.text && draft.attachments.length === 0 && !draft.focused) return;
  drafts.set(conversationId, joinDrafts(drafts.get(conversationId), draft));
}

/** Hands back a conversation's unsent message, once. */
export function takeComposerDraft(conversationId: string): ComposerDraft | undefined {
  const draft = drafts.get(conversationId);
  drafts.delete(conversationId);
  return draft;
}
