import type { LocalizedText } from "@/lib/i18n";
import { defineText, defineSourceText, localizeText } from "@/lib/i18n";
import { AI_NOT_CONFIGURED } from "@/api/aiNotConfigured";
import { FREE_AI_LIMIT_REACHED, FREE_LIMIT_REACHED } from "@/api/planRefusal";
/** Classification and retry-countdown model for stream-level agent
 *  errors. Stream errors arrive either as an `error` SSE event from
 *  the agent loop (message = humanized bucket, detail = raw provider
 *  exception) or as a thrown fetch error when the connection itself
 *  drops. Both paths classify here so the ErrorActionCard can offer
 *  the right recovery action. */

export type StreamErrorKind =
  | "rate_limit"
  | "context_length"
  | "timeout"
  | "network"
  | "tool_failure"
  | "session_expired"
  | "ai_not_configured"
  | "free_ai_limit_reached"
  | "too_many_runs"
  | "interrupted"
  | "internal";

/** Matched in priority order against the lowercased message + detail.
 *  Rate limits win over network markers because provider 429 bodies
 *  often mention connections; timeouts win over network because
 *  "connection timed out" is a timeout, not a drop. */
const KIND_MARKERS: ReadonlyArray<
  readonly [StreamErrorKind, readonly string[]]
> = [
  // Highest priority: an expired session is not a network or provider
  // problem, and telling the operator "the connection dropped" sends them
  // debugging the wrong thing. Retrying without signing in cannot succeed.
  ["session_expired", ["stream failed: 401", "session expired"]],
  [
    "rate_limit",
    [
      "rate limit",
      "rate-limit",
      "rate_limit",
      "429",
      "too many requests",
      "resource_exhausted",
      "resource exhausted",
      "quota",
      "overloaded",
    ],
  ],
  [
    "context_length",
    [
      "context_length_exceeded",
      "context length exceeded",
      "maximum context length",
      "context window",
      "too many tokens",
    ],
  ],
  [
    "timeout",
    ["timed out", "timeout", "deadline exceeded", "etimedout", "504", "408"],
  ],
  ["internal", ["previous_response_id"]],
  [
    "network",
    [
      "failed to fetch",
      "networkerror",
      "network error",
      "load failed",
      "econnreset",
      "econnrefused",
      "connection reset",
      "connection refused",
      "connection closed",
      "connection error",
      "nodename nor servname",
      "eai_again",
      "socket",
      "bad gateway",
      "service unavailable",
      "502",
      "503",
    ],
  ],
  [
    "tool_failure",
    ["tool call", "tool execution", "tool failed", "tool error", "tool_use"],
  ],
];

/** ``code`` is the server's machine-readable error code when the event
 *  carries one; a workspace that has not connected its own AI, or a free
 *  workspace that used this month's AI, is told so by code, never guessed
 *  from the text. Retrying cannot help, so the card offers the fix instead. */
export function classifyStreamError(
  message: string,
  detail: string | null,
  code?: unknown,
): StreamErrorKind {
  if (code === AI_NOT_CONFIGURED) return "ai_not_configured";
  if (code === FREE_AI_LIMIT_REACHED) return FREE_AI_LIMIT_REACHED;
  if (code === RUN_INTERRUPTED) return "interrupted";
  const haystack = `${message}\n${detail ?? ""}`.toLowerCase();
  for (const [kind, markers] of KIND_MARKERS) {
    if (markers.some((marker) => haystack.includes(marker))) return kind;
  }
  return "internal";
}

export const STREAM_ERROR_TITLES: Record<StreamErrorKind, LocalizedText> = {
  rate_limit: defineText("Hit the model provider's rate limit"),
  context_length: defineText("The model context could not be compacted"),
  timeout: defineText("The model provider timed out"),
  network: defineText("Connection dropped mid-run"),
  tool_failure: defineText("A tool failed during the run"),
  session_expired: defineText("Your session expired"),
  ai_not_configured: defineText("Connect your AI to continue"),
  free_ai_limit_reached: defineText("This month's included AI is used up"),
  too_many_runs: defineText("Several chats are still working"),
  interrupted: defineText("The run stopped before it finished"),
  internal: defineText("The run hit an error"),
};

/** Error code the server puts on the event it sends when a run stopped
 *  reporting progress without finishing. */
export const RUN_INTERRUPTED = "run_interrupted";

/** Error code of a start refused because the person's other chats fill the
 *  number that may work at once. */
export const TOO_MANY_RUNS = "too_many_runs";

/** Shown on a saved turn whose run is gone without finishing (its server
 *  went away mid-run). Its progress up to the last checkpoint is kept, and
 *  Retry resumes from that checkpoint. */
export function interruptedTurnMessage(): string {
  return defineSourceText(
    "This turn stopped reporting progress before it finished. Everything up to that point is saved, and Retry continues from there.",
  );
}

/** Human message for errors thrown client-side (fetch failures, bad
 *  HTTP status on stream start) where no server-humanized message
 *  exists. The raw error text becomes the copyable detail. */
export function describeCaughtStreamError(error: Error): {
  message: string;
  detail: string | null;
  kind: StreamErrorKind;
} {
  const kind: StreamErrorKind =
    error.name === AI_NOT_CONFIGURED
      ? "ai_not_configured"
      : error.name === FREE_AI_LIMIT_REACHED
        ? "free_ai_limit_reached"
        : error.name === TOO_MANY_RUNS
          ? "too_many_runs"
          : classifyStreamError(error.message, null);
  const messages: Record<StreamErrorKind, string> = {
    rate_limit: defineSourceText(
      "The model provider rejected the request because of a rate limit.",
    ),
    context_length: defineSourceText(
      "The conversation exceeded the model's context limit before Lodge could compact it.",
    ),
    timeout: defineSourceText("The request timed out before the run finished."),
    network: defineSourceText(
      "The connection to Lodge dropped before the run finished.",
    ),
    tool_failure: defineSourceText("A tool failed before the run finished."),
    session_expired: defineSourceText(
      "Your session expired, so the message was not sent.",
    ),
    ai_not_configured: defineSourceText(
      "This organization has not connected its own AI provider yet.",
    ),
    free_ai_limit_reached: defineSourceText(
      "This workspace used this month's included AI. Connect your own AI key or upgrade to keep going.",
    ),
    too_many_runs: defineSourceText(
      "Several of your chats are still working. Wait for one to finish before starting another.",
    ),
    interrupted: interruptedTurnMessage(),
    internal: defineSourceText("The run failed unexpectedly."),
  };
  if (kind === "too_many_runs") {
    return { message: messages[kind], detail: null, kind };
  }
  if (kind === "ai_not_configured" || kind === "free_ai_limit_reached") {
    // The server's sentence names what to do, and there are no further
    // details to show.
    return { message: error.message || messages[kind], detail: null, kind };
  }
  return { message: messages[kind], detail: error.message, kind };
}

/** Which refusal a stream-start answer is, by status and code: a workspace
 *  with no AI of its own connected (409), a person whose chats fill the
 *  number that may work at once (429), or a free workspace that used this
 *  month's AI (402, as the chat's own code or as the shared free-limit code
 *  for the AI allowance). */
function startRefusalName(
  status: number,
  detail: { code?: unknown; resource?: unknown },
): string | null {
  if (status === 409 && detail.code === AI_NOT_CONFIGURED)
    return AI_NOT_CONFIGURED;
  if (status === 429 && detail.code === TOO_MANY_RUNS) return TOO_MANY_RUNS;
  if (status !== 402) return null;
  if (detail.code === FREE_AI_LIMIT_REACHED) return FREE_AI_LIMIT_REACHED;
  if (detail.code === FREE_LIMIT_REACHED && detail.resource === "ai") {
    return FREE_AI_LIMIT_REACHED;
  }
  return null;
}

/** The error for a stream that failed to start. A refusal the user fixes in
 *  settings keeps the server's sentence and is named after its kind, so it
 *  classifies as ``ai_not_configured`` or ``free_ai_limit_reached``. */
export async function streamStartError(response: Response): Promise<Error> {
  if ([402, 409, 429].includes(response.status)) {
    try {
      const body = (await response.json()) as {
        detail?: { code?: unknown; message?: unknown; resource?: unknown };
      };
      const name = body.detail
        ? startRefusalName(response.status, body.detail)
        : null;
      if (body.detail && name) {
        const sentence =
          typeof body.detail.message === "string" ? body.detail.message : "";
        const refusal = new Error(sentence);
        refusal.name = name;
        return refusal;
      }
    } catch {
      // Not JSON: fall through to the status-only message.
    }
  }
  return new Error(
    defineSourceText("Stream failed: {value0}", { value0: response.status }),
  );
}

/** The text "Copy details" puts on the clipboard, which operators paste
 *  into support requests. The title table holds message descriptors, so the
 *  title is localized here: joining a descriptor directly into the text
 *  pasted "[object Object]" in place of the title. */
export function copyableStreamErrorText(
  title: LocalizedText,
  message: string,
  detail: string | null,
): string {
  return [
    localizeText(title),
    message,
    ...(detail ? ["", "Details:", detail] : []),
  ].join("\n");
}

export const STREAM_ERROR_AUTO_RETRY_SECONDS = 60;

export interface RetryCountdownHandle {
  cancel: () => void;
}

/** Tick once per second from `seconds` down to 0, then fire exactly
 *  once. `onTick` is called synchronously with the starting value so
 *  the UI shows the full countdown immediately. Cancel stops both
 *  ticking and firing. */
export function startRetryCountdown({
  seconds,
  onTick,
  onFire,
}: {
  seconds: number;
  onTick: (remaining: number) => void;
  onFire: () => void;
}): RetryCountdownHandle {
  let remaining = seconds;
  onTick(remaining);
  if (remaining <= 0) {
    onFire();
    return { cancel: () => undefined };
  }
  const id = setInterval(() => {
    remaining -= 1;
    onTick(remaining);
    if (remaining <= 0) {
      clearInterval(id);
      onFire();
    }
  }, 1000);
  return { cancel: () => clearInterval(id) };
}
