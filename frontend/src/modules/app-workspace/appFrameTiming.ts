import type { AppRpcTimingRecorder } from "./appRpcTiming";
import type { AppTimingAggregator } from "./appTimingAggregator";

/**
 * Timing messages from the app frame, which alone can see its own clock:
 * the end-to-end time of each request, a screen the app marked ready, and the
 * frame's vitals (when the app started, when it first drew something, and its
 * long tasks).
 *
 * The frame runs app code, so every field is untrusted. Durations are
 * validated by the aggregator, the screen name is reduced to a plain label,
 * and vitals arrive as running totals so a repeated or reordered message can
 * only be ignored, never double counted.
 */
export class AppFrameTiming {
  private readonly aggregator: AppTimingAggregator;
  private firstRenderSeen = false;
  private appStartSeen = false;
  private longTaskMs = 0;
  private longTaskCount = 0;

  constructor(aggregator: AppTimingAggregator) {
    this.aggregator = aggregator;
  }

  /** Handle a frame message; true when it was a timing message. */
  handle(data: unknown, rpc: AppRpcTimingRecorder | null): boolean {
    if (!data || typeof data !== "object") return false;
    const message = data as Record<string, unknown>;
    if (message.type === "rpc-timing") {
      if (Number.isSafeInteger(message.id)) {
        rpc?.frameTimed(message.id as number, message.wallMs);
      }
      return true;
    }
    if (message.type !== "app-timing") return false;
    if (message.kind === "screen") {
      this.aggregator.recordScreen(message.name, message.ms as number);
    } else if (message.kind === "vitals") {
      this.vitals(message);
    }
    return true;
  }

  private vitals(message: Record<string, unknown>): void {
    if (!this.appStartSeen && typeof message.appStartMs === "number") {
      this.appStartSeen = true;
      this.aggregator.recordAppStart(message.appStartMs);
    }
    if (!this.firstRenderSeen && typeof message.firstRenderMs === "number") {
      this.firstRenderSeen = true;
      this.aggregator.recordFirstRender(message.firstRenderMs);
    }
    const ms = message.longTaskMs;
    const count = message.longTaskCount;
    if (
      typeof ms === "number" &&
      typeof count === "number" &&
      Number.isFinite(ms) &&
      Number.isSafeInteger(count) &&
      ms >= this.longTaskMs &&
      count >= this.longTaskCount
    ) {
      this.aggregator.recordLongTasks(ms - this.longTaskMs, count - this.longTaskCount);
      this.longTaskMs = ms;
      this.longTaskCount = count;
    }
  }
}
