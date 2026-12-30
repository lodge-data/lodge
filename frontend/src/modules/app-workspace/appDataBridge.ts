import type { RequestConnection } from "@/modules/admin/connectors/contextualConnection";
import type {
  AppEmbedEvent,
  AppPreviewDiagnostics,
  AppPreviewEvent,
  AppRpcRequest,
  AppRpcResponse,
} from "./appPreviewProtocol";
import { AppCapabilityRequestError } from "./appCapabilityBridge";
import {
  AppNetworkEmbedRequestError,
  type AppEmbeddedNetworkHost,
} from "./appEmbeddedNetwork";
import {
  AppApiFailureError,
  AppApiJsonBuffer,
  AppApiRequestError,
  apiRequestRpcError,
  isRawJsonApiRequest,
  isTransientApiFailure,
  repeatDropped,
  isAppApiRpcMethod,
  isAppApiWriteRequest,
} from "./appApiProxyBridge";
import { apiFailureRpcError } from "./appApiErrors";
import {
  appRpcEncodeText,
  appRpcPayloadSize,
  appRpcTransferables,
} from "./appRpcPayload";
import { AppRpcRequestQueue } from "./appRpcRequestQueue";
import { AppRpcReadCache } from "./appRpcReadCache";
import {
  AppRuntimeContextError,
  type AppRuntimeContext,
} from "./appRuntimeContext";
import { defineSourceText } from "@/lib/i18n";
import { existingPendingOperationRunId } from "./appOperationApprovalRequest";
import { AppRequestValidationError, dispatchRpc } from "./appRpcDispatch";
import { observeApiAttempts } from "@/api/responseObserver";
import { AppFrameTiming } from "./appFrameTiming";
import {
  AppRpcTimingRecorder,
  failureStatus,
  utf8ByteLength,
} from "./appRpcTiming";
import type { AppTimingAggregator } from "./appTimingAggregator";
import {
  MAX_VALUE_MENU_REFS,
  parseValueMenuRequest,
  type ValueMenuRequest,
} from "@/modules/lineage/valueSource/valueMenuRequest";

// A JSON result up to this size is posted as a live object: the browser
// structured-clones it, which is cheap enough at this scale and keeps the
// common read on the simplest path. Past it the result travels as its UTF-8
// JSON in a transferred buffer, so ownership moves to the preview frame
// instead of every node being duplicated and held in both frames at once.
export const MAX_INLINE_RESPONSE_BYTES = 5 * 1024 * 1024;
// One ceiling for every response, whichever way it travels. It bounds what a
// runaway read can make the host hold, and eight reads run concurrently.
export const MAX_RESPONSE_BYTES = 32 * 1024 * 1024;
const MAX_REQUEST_BYTES = 256 * 1024;
const MAX_PREVIEW_EVENT_BYTES = 64 * 1024;
const MAX_PREVIEW_EVENTS_PER_MINUTE = 20;
/** Opens closer together than this are one gesture; it bounds the reads app
 *  code can make the host's menu run as the viewer. */
const MIN_VALUE_MENU_INTERVAL_MS = 250;

class AppQueueFullError extends Error {}

/** A failed read, explained: a 404 may be an item the viewer cannot open. */
function dataRequestFailure(error: unknown): string {
  if (!(error instanceof Error))
    return defineSourceText("App data request failed.");
  if (failureStatus(error) === 404)
    return defineSourceText(
      "App data request failed: {value0}. If it exists, it is not shared with you, for example because it is still in someone's My files. Ask the app's author to share it.",
      { value0: error.message },
    );
  return defineSourceText("App data request failed: {value0}", {
    value0: error.message,
  });
}

/** Safe to send again after a cut connection: a read, or a creation whose
 *  idempotency key makes the server return the first run instead of a second. */
function isRepeatableRequest(request: AppRpcRequest): boolean {
  if (!isAppApiRpcMethod(request.method)) return false;
  if (!isAppApiWriteRequest(request.args)) return true;
  return (
    typeof (request.args as { idempotencyKey?: unknown }).idempotencyKey ===
    "string"
  );
}

const READ_ONLY_METHODS = new Set([
  "apiBinary",
  "capabilities",
  "describe",
  "getOutbox",
  // A map or network pane draws; what it saves goes through its own frame.
  "networkEmbedCommand",
  "networkEmbedConfigure",
  "networkEmbedLayout",
  "networkEmbedMount",
  "networkEmbedUnmount",
  "publishContext",
  "refreshData",
  "searchAddresses",
  "viewer",
]);

/** Whether a request does something rather than reads something. A method this
 *  list does not know counts as doing something. */
function changesData({ method, args }: AppRpcRequest): boolean {
  if (isAppApiRpcMethod(method)) return isAppApiWriteRequest(args);
  if (method === "fetch") {
    const verb = (args as { method?: unknown } | null)?.method ?? "GET";
    return verb !== "GET";
  }
  return !READ_ONLY_METHODS.has(method);
}

/** Answers one app request; a host's own replacement for the signed-in one. */
export type AppRpcDispatcher = (
  request: AppRpcRequest,
  signal: AbortSignal,
) => Promise<unknown>;

/** Where the bridge sends an app's requests: the signed-in dispatcher for a
 *  project, or a host's own dispatcher (a public app's reaches only its
 *  publication's read routes). */
export type AppRpcTarget =
  | { projectId: string; dispatch?: undefined }
  | { projectId?: undefined; dispatch: AppRpcDispatcher };

export interface AppDataBridgeHostOptions {
  port: MessagePort;
  onEvent: (event: AppPreviewEvent) => void;
  onDiagnostics?: (diagnostics: AppPreviewDiagnostics) => void;
  onContext?: (context: AppRuntimeContext) => void;
  /** Names the workspace on app review decisions (approve, reject, request
   *  revision) so the run's audit trail records which app they came from. */
  workspaceId?: string;
  /** Opens the host-owned approval surface when sandboxed app code creates,
   *  or encounters, a run that still needs a human decision. Skipped when the
   *  creation was made with `approval: "app"`: that app presents the decision
   *  itself and approves or rejects through the SDK, acting as the viewing
   *  user under the same server checks as the host dialog. */
  onOperationApprovalRequired?: (runId: string) => void;
  onConnectionRequired?: RequestConnection;
  embeddedNetworkHost?: AppEmbeddedNetworkHost;
  /** Hands the caller the one sanctioned host-to-app push: a scoped embed
   *  event (today, a summary-card action link click) posted on this bridge's
   *  port. Everything else on the port stays request/response. The sender
   *  goes silent once the bridge is disposed. */
  registerEmbedEventSender?: (
    send: (
      embedId: string,
      name: string,
      payload: Record<string, unknown>,
    ) => void,
  ) => void;
  /** Collects what each data request cost the app, as aggregates. */
  timing?: AppTimingAggregator;
  /** Shows Lodge's source menu for a right-clicked tagged value, at the
   *  frame-relative point the request names. */
  onValueMenu?: (request: ValueMenuRequest) => void;
  /** A host may exclude live, credential-bound reads from the frame cache. */
  cacheRead?: (request: AppRpcRequest) => boolean;
  /** Refuses writes for the whole session. Set while the agent clicks through
   *  an app, so a press on Approve approves nothing, now or after a delay. */
  readOnly?: boolean;
  /** Optional host-scoped read cache shared across tab remounts. */
  readCache?: AppRpcReadCache;
}

export type AppDataBridgeOptions = AppDataBridgeHostOptions & AppRpcTarget;

export function attachAppDataBridge(options: AppDataBridgeOptions): () => void {
  const {
    port,
    onEvent,
    onDiagnostics,
    onContext,
    workspaceId,
    onOperationApprovalRequired,
    onConnectionRequired,
    embeddedNetworkHost,
    registerEmbedEventSender,
    timing,
    onValueMenu,
  } = options;
  let closed = false;
  const readOnly = options.readOnly === true;
  const rpcTiming = timing ? new AppRpcTimingRecorder(timing) : null;
  const frameTiming = timing ? new AppFrameTiming(timing) : null;
  registerEmbedEventSender?.((embedId, name, payload) => {
    if (closed) return;
    port.postMessage({
      type: "embed-event",
      embedId,
      name,
      payload,
    } satisfies AppEmbedEvent);
  });
  const requestQueue = new AppRpcRequestQueue();
  const ownsReadCache = options.readCache === undefined;
  const readCache = options.readCache ?? new AppRpcReadCache();
  let hasServedDataRpc = false;
  let eventTimes: number[] = [];
  let lastValueMenuAt = 0;
  let lastEventKey: string | null = null;
  const requestIds = new Set<number>();
  const controllers = new Set<AbortController>();

  port.onmessage = (message: MessageEvent<unknown>) => {
    const data = message.data;
    if (
      data &&
      typeof data === "object" &&
      (data as { type?: unknown }).type === "preview-diagnostics"
    ) {
      // Reported once per run, not per event, so it is exempt from the
      // per-minute event budget that guards against a chatty preview.
      onDiagnostics?.(data as AppPreviewDiagnostics);
      return;
    }
    if (frameTiming?.handle(data, rpcTiming)) return;
    if (
      data &&
      typeof data === "object" &&
      (data as { type?: unknown }).type === "preview-event"
    ) {
      const event = data as AppPreviewEvent;
      if (
        (event.level === "ready" || event.level === "error") &&
        typeof event.message === "string"
      ) {
        const eventBytes = new TextEncoder().encode(event.message).byteLength;
        const now = Date.now();
        eventTimes = eventTimes.filter((time) => now - time < 60_000);
        if (
          eventBytes > MAX_PREVIEW_EVENT_BYTES ||
          eventTimes.length >= MAX_PREVIEW_EVENTS_PER_MINUTE
        ) {
          onEvent({
            type: "preview-event",
            level: "error",
            message: defineSourceText(
              "Preview stopped after exceeding its diagnostic event limit.",
            ),
          });
          for (const controller of controllers) controller.abort();
          controllers.clear();
          closed = true;
          port.onmessage = null;
          port.close();
          return;
        }
        const eventKey = `${event.level}:${event.message}`;
        if (eventKey === lastEventKey) return;
        lastEventKey = eventKey;
        eventTimes.push(now);
        onEvent(event);
      }
      return;
    }
    if (!data || typeof data !== "object") return;
    const request = data as Partial<AppRpcRequest>;
    if (
      request.type !== "rpc" ||
      !Number.isSafeInteger(request.id) ||
      typeof request.method !== "string" ||
      requestIds.has(request.id as number)
    ) {
      return;
    }
    const id = request.id as number;
    const respond = (
      response: AppRpcResponse,
      transferables?: Transferable[],
    ) => {
      if (closed) return;
      port.postMessage(
        response,
        transferables ??
          appRpcTransferables(response.resultBuffer ?? response.result),
      );
    };
    if (request.method === "valueMenu") {
      // Answered before the request size cap: a derived value may list more
      // inputs than an ordinary request carries, and the parser holds the
      // list to its own bound. Nothing is read here; the host's menu reads
      // as the viewer, and the frame only learns the request was accepted.
      const parsed = parseValueMenuRequest(request.args);
      const now = Date.now();
      if (parsed.ok && now - lastValueMenuAt >= MIN_VALUE_MENU_INTERVAL_MS) {
        lastValueMenuAt = now;
        onValueMenu?.(parsed.request);
      }
      respond(
        parsed.ok
          ? { type: "rpc-result", id, result: null }
          : {
              type: "rpc-result",
              id,
              error:
                parsed.reason === "too_many_refs"
                  ? defineSourceText(
                      "A value listed {value0} inputs; the source menu shows at most {value1}.",
                      { value0: parsed.count ?? 0, value1: MAX_VALUE_MENU_REFS },
                    )
                  : defineSourceText(
                      "A tagged value named Lodge data the source menu could not read.",
                    ),
            },
      );
      return;
    }
    let requestBytes: number;
    try {
      requestBytes = appRpcPayloadSize(request);
    } catch {
      respond({
        type: "rpc-result",
        id,
        error: defineSourceText("App data request is not valid JSON."),
      });
      return;
    }
    if (requestBytes > MAX_REQUEST_BYTES) {
      respond({
        type: "rpc-result",
        id,
        error: defineSourceText("App data request exceeds {value0} bytes.", {
          value0: MAX_REQUEST_BYTES,
        }),
      });
      return;
    }
    requestIds.add(id);
    const rpcRequest = request as AppRpcRequest;
    if (readOnly && changesData(rpcRequest)) {
      respond({
        type: "rpc-result",
        id,
        error: defineSourceText(
          "Nothing was saved: the app is only being looked at.",
        ),
      });
      return;
    }
    const timed = rpcTiming?.start(id, rpcRequest.method, rpcRequest.args);
    if (rpcRequest.method === "refreshData") {
      // Ignore mount-time refreshData() before the first read on a shared
      // scope-validated cache so tab switches stay instant; explicit post-load
      // reloads and isolated bridges still clear immediately.
      if (ownsReadCache || hasServedDataRpc) readCache.clear();
    } else {
      hasServedDataRpc = true;
    }
    const load = (): Promise<unknown> =>
      requestQueue
        .acquire(rpcRequest.method, rpcRequest.args)
        .then((releaseRequest) => {
          if (!releaseRequest || closed) {
            releaseRequest?.();
            throw new AppQueueFullError("App request queue is full.");
          }
          const controller = new AbortController();
          controllers.add(controller);
          if (timed) {
            observeApiAttempts(controller.signal, (observation) =>
              timed.attempt(observation),
            );
          }
          const send = (): Promise<unknown> =>
            options.dispatch !== undefined
              ? options.dispatch(rpcRequest, controller.signal)
              : dispatchRpc(
                  options.projectId,
                  rpcRequest,
                  controller.signal,
                  onContext,
                  embeddedNetworkHost,
                  onOperationApprovalRequired,
                  workspaceId,
                  onConnectionRequired
                    ? (requirement, signal) => {
                        timed?.waitingOnPerson();
                        port.postMessage({ type: "rpc-waiting", id });
                        return onConnectionRequired(requirement, signal);
                      }
                    : undefined,
                );
          const dispatchPromise = isRepeatableRequest(rpcRequest)
            ? repeatDropped(send, controller.signal)
            : send();
          return dispatchPromise.finally(() => {
            releaseRequest();
            controllers.delete(controller);
          });
        });
    // Check the read cache BEFORE acquiring a queue slot so cache hits and
    // duplicate in-flight reads never wait behind slow requests in the FIFO.
    // A transferred buffer is detached after posting, so it cannot live in
    // the object read cache. The server's summary cache still owns reuse.
    const resultPromise =
      options.cacheRead?.(rpcRequest) === false ||
      isRawJsonApiRequest(rpcRequest.method, rpcRequest.args)
        ? load()
        : readCache.run(rpcRequest.method, rpcRequest.args, load);
    void resultPromise
      .then((result) => {
        if (closed) return;
        if (
          isAppApiRpcMethod(rpcRequest.method) &&
          isAppApiWriteRequest(rpcRequest.args)
        ) {
          readCache.clear();
        }
        if (result instanceof AppApiJsonBuffer) {
          if (result.buffer.byteLength > MAX_RESPONSE_BYTES) {
            throw new AppRequestValidationError(
              `App data response exceeds ${MAX_RESPONSE_BYTES} bytes.`,
            );
          }
          timed?.finish({ status: 200, bytes: result.buffer.byteLength });
          respond({
            type: "rpc-result",
            id,
            resultBuffer: result.buffer,
          }, [result.buffer]);
          return;
        }
        // Plain JSON `api` responses carry no transferable buffers; skip tree walk.
        const transferables = isAppApiRpcMethod(rpcRequest.method)
          ? []
          : appRpcTransferables(result);
        if (transferables.length) {
          const payloadBytes = appRpcPayloadSize(result);
          if (payloadBytes > MAX_RESPONSE_BYTES) {
            throw new AppRequestValidationError(
              `App data response exceeds ${MAX_RESPONSE_BYTES} bytes.`,
            );
          }
          timed?.finish({ status: 200, bytes: payloadBytes });
          respond({ type: "rpc-result", id, result }, transferables);
          return;
        }
        const json = result === undefined ? null : JSON.stringify(result);
        if (json === null || json.length * 3 <= MAX_INLINE_RESPONSE_BYTES) {
          if (timed) {
            timed.finish({
              status: 200,
              bytes: json === null ? 0 : utf8ByteLength(json),
            });
          }
          respond({ type: "rpc-result", id, result }, []);
          return;
        }
        if (json.length > MAX_RESPONSE_BYTES) {
          throw new AppRequestValidationError(
            `App data response exceeds ${MAX_RESPONSE_BYTES} bytes.`,
          );
        }
        // The read cache holds the object rather than this buffer, so a
        // cache hit re-encodes instead of posting one already transferred.
        const encoded = appRpcEncodeText(json);
        if (encoded.byteLength > MAX_RESPONSE_BYTES) {
          throw new AppRequestValidationError(
            `App data response exceeds ${MAX_RESPONSE_BYTES} bytes.`,
          );
        }
        timed?.finish({ status: 200, bytes: encoded.byteLength });
        respond(
          encoded.byteLength > MAX_INLINE_RESPONSE_BYTES
            ? { type: "rpc-result", id, resultBuffer: encoded }
            : { type: "rpc-result", id, result },
          encoded.byteLength > MAX_INLINE_RESPONSE_BYTES ? [encoded] : [],
        );
      })
      .catch((error: unknown) => {
        if (closed) return;
        if (error instanceof AppQueueFullError) {
          respond({
            type: "rpc-result",
            id,
            error: defineSourceText("App request queue is full."),
          });
          return;
        }
        if (error instanceof AppApiFailureError) {
          const runId = existingPendingOperationRunId(
            rpcRequest.args,
            error.details,
          );
          if (runId) onOperationApprovalRequired?.(runId);
        }
        // A transient refusal of a read is retried by the SDK; a write's
        // failure (AppApiFailureError) is never retried and always reported.
        if (
          error instanceof AppApiFailureError
            ? error.reportAsPreviewError
            : !isTransientApiFailure(error)
        ) {
          onEvent({
            type: "preview-event",
            level: "error",
            message: dataRequestFailure(error),
          });
        }
        timed?.finish({ status: failureStatus(error), bytes: 0 });
        respond({
          type: "rpc-result",
          id,
          error:
            error instanceof AppApiFailureError
              ? apiFailureRpcError(error)
              : (apiRequestRpcError(
                  error,
                  defineSourceText("App data request failed."),
                ) ??
                (error instanceof AppRequestValidationError ||
                  error instanceof AppCapabilityRequestError ||
                  error instanceof AppNetworkEmbedRequestError ||
                  error instanceof AppApiRequestError ||
                  error instanceof AppRuntimeContextError
                  ? error.message
                  : defineSourceText("App data request failed."))),
        });
      })
      .finally(() => {
        requestIds.delete(id);
      });
  };
  port.start();

  return () => {
    if (closed) return;
    closed = true;
    requestQueue.close();
    if (ownsReadCache) readCache.clear();
    rpcTiming?.flushPending();
    for (const controller of controllers) controller.abort();
    controllers.clear();
    port.onmessage = null;
    port.close();
  };
}
