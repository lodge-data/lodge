import { ConfirmAccessChange, type MovePreview } from "./api";
import { defineText } from "@/lib/i18n";
import type { useConfirm } from "@/providers/ConfirmProvider";

/** The person's answer to a move that crosses the edge of their My files. */
export interface MyFilesChoice {
  keepSharing: boolean;
}

export type ConfirmMyFiles = (
  preview: MovePreview,
) => Promise<MyFilesChoice | null>;

function crossesMyFiles(preview: object): preview is MovePreview {
  const move = preview as Partial<MovePreview>;
  return Boolean(move.leaving_my_files_count || move.entering_my_files_count);
}

/** Everything the person reviewed: the preview without its single-use token. */
function previewFacts(preview: object): string {
  return JSON.stringify({ ...preview, confirmation_token: null });
}

/**
 * Every retry is confirmed against the server's current, exact transition.
 * Choosing to keep sharing lists changes the server's confirmation token, so
 * the next refusal is accepted without asking again when its facts are the
 * ones the person just reviewed.
 */
export async function confirmedLibraryChange<T>(
  apply: (token?: string, keepSharing?: boolean) => Promise<T>,
  confirm: ReturnType<typeof useConfirm>,
  confirmMyFiles?: ConfirmMyFiles,
): Promise<T | null> {
  let token: string | undefined;
  let keepSharing = false;
  let reviewed: string | null = null;
  for (;;) {
    try {
      return await apply(token, keepSharing);
    } catch (error) {
      if (!(error instanceof ConfirmAccessChange)) throw error;
      const preview = error.preview;
      const facts = previewFacts(preview);
      if (reviewed === facts) {
        reviewed = null;
        token = preview.confirmation_token;
        continue;
      }
      if (confirmMyFiles && crossesMyFiles(preview)) {
        const choice = await confirmMyFiles(preview);
        if (!choice) return null;
        if (choice.keepSharing !== keepSharing) {
          keepSharing = choice.keepSharing;
          reviewed = facts;
          token = undefined;
          continue;
        }
        token = preview.confirmation_token;
        continue;
      }
      const description =
        "messages" in preview ? preview.messages.join("\n") : preview.message;
      if (
        !(await confirm({
          title: defineText("Change who can see these items?"),
          description:
            description ??
            defineText("Review this access change before continuing."),
          confirmLabel: defineText("Confirm change"),
        }))
      )
        return null;
      token = preview.confirmation_token;
    }
  }
}
