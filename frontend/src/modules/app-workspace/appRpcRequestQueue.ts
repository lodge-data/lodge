type RequestLane = "data" | "media";

type LaneState = {
  active: number;
  waiting: Array<(release: (() => void) | null) => void>;
};

const MAX_CONCURRENT: Record<RequestLane, number> = {
  data: 8,
  media: 4,
};
const MAX_QUEUED_PER_LANE = 1_000;

/**
 * Avatars get their own lane so a wall of them cannot starve ordinary data
 * reads.
 *
 * The split is on the route, not on the RPC name: avatars, file content and
 * the packed graph all arrive as `apiBinary` now, but only avatars are issued
 * in bulk. Putting all three on the 4-wide media lane would queue a graph
 * fetch behind a grid of avatars, which is the head-of-line blocking this
 * lane exists to prevent, only inverted.
 */
function requestLane(method: string, args: unknown): RequestLane {
  if (method !== "apiBinary") return "data";
  const path =
    args && typeof args === "object" && !Array.isArray(args)
      ? (args as { path?: unknown }).path
      : undefined;
  return typeof path === "string" && path.endsWith("/avatar") ? "media" : "data";
}

export class AppRpcRequestQueue {
  private readonly state: Record<RequestLane, LaneState> = {
    data: { active: 0, waiting: [] },
    media: { active: 0, waiting: [] },
  };
  private closed = false;

  acquire(method: string, args?: unknown): Promise<(() => void) | null> {
    if (this.closed) return Promise.resolve(null);
    const lane = requestLane(method, args);
    const state = this.state[lane];
    if (state.active >= MAX_CONCURRENT[lane]) {
      if (state.waiting.length >= MAX_QUEUED_PER_LANE) {
        return Promise.resolve(null);
      }
      return new Promise((resolve) => state.waiting.push(resolve));
    }

    state.active += 1;
    return Promise.resolve(this.releaseFor(lane));
  }

  close(): void {
    if (this.closed) return;
    this.closed = true;
    for (const state of Object.values(this.state)) {
      for (const resolve of state.waiting.splice(0)) resolve(null);
    }
  }

  private releaseFor(lane: RequestLane): () => void {
    let released = false;
    return () => {
      if (released) return;
      released = true;
      const state = this.state[lane];
      const next = state.waiting.shift();
      if (next && !this.closed) {
        next(this.releaseFor(lane));
      } else {
        state.active -= 1;
        next?.(null);
      }
    };
  }
}
