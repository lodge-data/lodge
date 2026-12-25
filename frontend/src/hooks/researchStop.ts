
import { defineSourceText } from "@/lib/i18n";
const STOP_TIMEOUT_MS = 15_000;
const STOP_POLL_MS = 250;

interface ConfirmStopOptions {
  fetchImpl?: typeof fetch;
  now?: () => number;
  wait?: (milliseconds: number) => Promise<void>;
}

export class ResearchStopDelayedError extends Error {
  constructor() {
    super("The agent is still stopping; you can keep working in this chat");
    this.name = "ResearchStopDelayedError";
  }
}

export async function confirmResearchRunStopped(
  conversationId: string,
  options: ConfirmStopOptions = {},
): Promise<void> {
  const fetchImpl = options.fetchImpl ?? fetch;
  const now = options.now ?? Date.now;
  const wait =
    options.wait ??
    ((milliseconds: number) =>
      new Promise((resolve) => window.setTimeout(resolve, milliseconds)));

  const response = await fetchImpl(
    `/api/research/stream/${conversationId}/cancel`,
    { method: "POST", credentials: "include" },
  );
  if (!response.ok) {
    throw new Error(defineSourceText("Stop request failed ({value0})", { value0: response.status }));
  }

  const deadline = now() + STOP_TIMEOUT_MS;
  while (now() < deadline) {
    const status = await fetchImpl(
      `/api/research/stream/${conversationId}/active`,
      { credentials: "include" },
    );
    if (!status.ok) {
      throw new Error(defineSourceText("Could not confirm stop ({value0})", { value0: status.status }));
    }
    const body = (await status.json()) as { active?: boolean };
    if (body.active !== true) return;
    await wait(STOP_POLL_MS);
  }
  throw new ResearchStopDelayedError();
}
