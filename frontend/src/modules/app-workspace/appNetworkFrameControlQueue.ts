import { defineSourceText } from "@/lib/i18n";
import type { AppNetworkFrameRequest } from "./appNetworkEmbedProtocol";

const CONTROL_TYPES = new Set([
  "command",
  "configure",
  "picture",
  "theme",
] as const);

export type AppNetworkFrameControlRequest = Extract<
  AppNetworkFrameRequest,
  { type: typeof CONTROL_TYPES extends Set<infer T> ? T : never }
>;

function isControlRequest(
  request: AppNetworkFrameRequest,
): request is AppNetworkFrameControlRequest {
  return (CONTROL_TYPES as Set<string>).has(request.type);
}

const MAX_PENDING_CONTROL_REQUESTS = 64;

/**
 * Start listening before the embedded frame's first authenticated fetch.
 *
 * The MessagePort must be started so the fetch bridge can load `/auth/me`, but
 * React installs the pane command handler only after that request completes.
 * Without this queue, a command sent immediately after mount is dispatched to
 * the already-started port with no command listener and is lost forever.
 */
export function attachAppNetworkFrameControlQueue(port: MessagePort): {
  subscribe: (
    listener: (request: AppNetworkFrameControlRequest) => void,
  ) => () => void;
  dispose: () => void;
} {
  let listener: ((request: AppNetworkFrameControlRequest) => void) | null =
    null;
  let pending: AppNetworkFrameControlRequest[] = [];

  const onMessage = (event: MessageEvent<AppNetworkFrameRequest>) => {
    const request = event.data;
    if (!isControlRequest(request)) return;
    if (listener) {
      listener(request);
      return;
    }
    if (pending.length >= MAX_PENDING_CONTROL_REQUESTS) {
      if (request.type === "command" || request.type === "picture") {
        port.postMessage({
          type: "request-result",
          requestId: request.requestId,
          error: defineSourceText("Embedded network startup received too many pending commands."),
        });
      }
      return;
    }
    pending.push(request);
  };

  port.addEventListener("message", onMessage);
  port.start();

  return {
    subscribe(next) {
      listener = next;
      const queued = pending;
      pending = [];
      queued.forEach((request) => next(request));
      return () => {
        if (listener === next) listener = null;
      };
    },
    dispose() {
      listener = null;
      pending = [];
      port.removeEventListener("message", onMessage);
    },
  };
}
