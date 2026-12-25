import { apiFetch } from "@/api/client";

/** Backend acknowledgement that a steering message was queued for the
 *  conversation's live run. */
export interface SteerAcceptedResponse {
  status: "queued";
  message_id: string;
  created_at: string;
}

export type MidRunSubmitOutcome = "steered" | "queued";

/**
 * Route a composer submit that happens while a run is streaming.
 *
 * Text-only prompts go to the steering endpoint so the live agent picks
 * them up between loop iterations. Prompts with attachments always take
 * the local queue: the steering pipeline carries text only, and the
 * queued path already materializes attachments correctly at run end.
 *
 * Any steer failure (404 because the run just ended, network drop, 5xx)
 * falls back to the local queue -- the message is never lost, and the
 * queue resubmits it as a normal turn once the stream closes.
 */
export async function submitPromptDuringRun(args: {
  conversationId: string;
  text: string;
  /** False for what steering cannot carry: attachments, or a new goal. */
  textOnly: boolean;
  onSteered: (text: string) => void;
  enqueueLocally: () => void;
}): Promise<MidRunSubmitOutcome> {
  if (args.textOnly) {
    const accepted = await steerActiveRun(args.conversationId, args.text);
    if (accepted) {
      args.onSteered(args.text);
      return "steered";
    }
  }
  args.enqueueLocally();
  return "queued";
}

async function steerActiveRun(
  conversationId: string,
  text: string,
): Promise<SteerAcceptedResponse | null> {
  try {
    return await apiFetch<SteerAcceptedResponse>(
      `/research/conversations/${conversationId}/steer`,
      {
        method: "POST",
        body: JSON.stringify({ text }),
      },
    );
  } catch {
    return null;
  }
}
