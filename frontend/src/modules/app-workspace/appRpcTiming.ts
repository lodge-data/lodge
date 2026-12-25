import type { ApiAttemptObservation } from "@/api/responseObserver";
import { isAllowedAppApiRoute } from "./appApiProxyBridge";
import { isAllowedAppBinaryPath } from "./appApiBinaryBridge";
import type { AppTimingAggregator } from "./appTimingAggregator";
import { wholeMilliseconds } from "./appTimingHistogram";
import { appRouteTemplate } from "./appTimingRoute";

/**
 * Measures each data request an app makes through the host bridge.
 *
 * The host sees a request arrive, wait for a slot, run, and answer; only the
 * app frame sees the answer land after it has been transferred and parsed.
 * So the host keeps the facts it knows (route template, status, the server's
 * own time, bytes, whether it retried) until the frame reports its end-to-end
 * wall time for the same request id, and records them together. Nothing is
 * recorded from a request body, query, id, or token: the route is reduced to
 * a template here, and the aggregator has no field for anything else.
 */

const MAX_PENDING = 256;

interface RpcOutcome {
  /** Used when the HTTP layer reported no status (cache hit, non-HTTP method). */
  status: number;
  bytes: number;
}

export interface RpcTimingHandle {
  /** One HTTP attempt finished; the last one wins, and a second marks a retry. */
  attempt(observation: ApiAttemptObservation): void;
  /** The host is waiting on the person (connecting an account); not latency. */
  waitingOnPerson(): void;
  finish(outcome: RpcOutcome): void;
}

interface Pending {
  route: string;
  status: number;
  serverMs: number | null;
  bytes: number;
  retried: boolean;
  hostWallMs: number;
  excluded: boolean;
}

const KNOWN_RPC_METHODS = new Set([
  "capabilities",
  "describe",
  "call",
  "fetch",
  "apiUpload",
]);

function objectPath(args: unknown): { method: string; path: unknown } | null {
  if (!args || typeof args !== "object" || Array.isArray(args)) return null;
  const request = args as { method?: unknown; path?: unknown };
  return {
    method: typeof request.method === "string" ? request.method : "GET",
    path: request.path,
  };
}

/** The route key a request is recorded under: a template, or an `RPC` word. */
export function rpcRouteKey(method: string, args: unknown): string {
  if (method === "api") {
    const request = objectPath(args);
    if (
      request &&
      typeof request.path === "string" &&
      isAllowedAppApiRoute(request.method, request.path)
    ) {
      return `${request.method} ${appRouteTemplate(request.path)}`;
    }
    return "RPC rejected";
  }
  if (method === "apiBinary") {
    const request = objectPath(args);
    if (
      request &&
      typeof request.path === "string" &&
      isAllowedAppBinaryPath(request.path)
    ) {
      return `GET ${appRouteTemplate(request.path)}`;
    }
    return "RPC rejected";
  }
  return KNOWN_RPC_METHODS.has(method) ? `RPC ${method}` : "RPC other";
}

/** UTF-8 size of a string without allocating its encoding. */
export function utf8ByteLength(text: string): number {
  let bytes = 0;
  for (let index = 0; index < text.length; index += 1) {
    const code = text.charCodeAt(index);
    if (code < 0x80) bytes += 1;
    else if (code < 0x800) bytes += 2;
    else if (code >= 0xd800 && code <= 0xdbff) {
      // A surrogate pair is one 4-byte code point.
      bytes += 4;
      index += 1;
    } else bytes += 3;
  }
  return bytes;
}

/** The HTTP status behind a failed request, or 0 when it never got one. */
export function failureStatus(error: unknown): number {
  const status = (error as { status?: unknown } | null)?.status;
  return typeof status === "number" && Number.isInteger(status) ? status : 0;
}

export class AppRpcTimingRecorder {
  private readonly pending = new Map<number, Pending>();
  private readonly aggregator: AppTimingAggregator;
  private readonly now: () => number;

  constructor(
    aggregator: AppTimingAggregator,
    now: () => number = () => performance.now(),
  ) {
    this.aggregator = aggregator;
    this.now = now;
  }

  start(id: number, method: string, args: unknown): RpcTimingHandle {
    const route = rpcRouteKey(method, args);
    const receivedAt = this.now();
    let attempts = 0;
    let observation: ApiAttemptObservation | null = null;
    let excluded = false;
    return {
      attempt: (next) => {
        attempts += 1;
        observation = next;
      },
      waitingOnPerson: () => {
        excluded = true;
      },
      finish: (outcome) => {
        this.hold(id, {
          route,
          status: observation?.status ?? outcome.status,
          serverMs: observation?.serverMs ?? null,
          bytes: outcome.bytes,
          retried: attempts > 1,
          hostWallMs: this.now() - receivedAt,
          excluded,
        });
      },
    };
  }

  /** The app frame's own end-to-end time for a request the host answered. */
  frameTimed(id: number, wallMs: unknown): void {
    const held = this.pending.get(id);
    if (!held) return;
    this.pending.delete(id);
    const wall = wholeMilliseconds(wallMs);
    this.record(held, wall ?? held.hostWallMs);
  }

  /** Record what is still waiting on a frame report, using the host's time. */
  flushPending(): void {
    for (const held of this.pending.values()) this.record(held, held.hostWallMs);
    this.pending.clear();
  }

  private hold(id: number, held: Pending): void {
    this.pending.set(id, held);
    if (this.pending.size <= MAX_PENDING) return;
    const oldest = this.pending.entries().next().value as
      | [number, Pending]
      | undefined;
    if (!oldest) return;
    this.pending.delete(oldest[0]);
    this.record(oldest[1], oldest[1].hostWallMs);
  }

  private record(held: Pending, wallMs: number): void {
    if (held.excluded) return;
    this.aggregator.recordRequest({
      route: held.route,
      status: held.status,
      wallMs,
      serverMs: held.serverMs,
      bytes: held.bytes,
      retried: held.retried,
    });
  }
}
