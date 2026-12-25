import { toast } from "sonner";

import { defineText, sourceText } from "@/lib/i18n";

export const AI_NOT_CONFIGURED = "ai_not_configured";
export const AI_SETTINGS_PATH = "/admin/ai";
/** Label of every action that sends the user to AI settings. */
export const OPEN_AI_SETTINGS_LABEL = defineText("Open AI settings");

/** Tell the user, once per refusal burst, that this workspace must connect
 *  its own AI, with a link to AI settings. Every API call that needs AI the
 *  workspace has not connected answers 409 with this code, so one shared
 *  toast replaces a generic error on each screen. */
export function announceAINotConfigured(
  message: string,
  translate: (text: string) => string,
): void {
  toast.error(message, {
    // Several reads on one screen can be refused together; show one toast.
    id: AI_NOT_CONFIGURED,
    action: {
      label: translate(sourceText(OPEN_AI_SETTINGS_LABEL)),
      onClick: () => window.location.assign(AI_SETTINGS_PATH),
    },
  });
}
