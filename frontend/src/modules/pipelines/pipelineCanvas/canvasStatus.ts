import type { CanvasStatus } from "@/modules/canvas";

/**
 * Map a pipeline node's run status onto the shared canvas vocabulary.
 *
 * Run statuses are richer than the canvas needs -- the canvas only has to say
 * what colour the status dot is and whether it pulses. The node still prints
 * the original status text, so nothing is lost by collapsing here.
 */
const STATUS_MAP: Record<string, CanvasStatus> = {
  succeeded: "succeeded",
  failed: "failed",
  running: "running",
  awaiting_approval: "blocked",
  blocked: "blocked",
  cancelled: "skipped",
  skipped: "skipped",
  pending: "idle",
  queued: "ready",
  ready: "ready",
};

export function canvasStatusFor(status: string | null | undefined): CanvasStatus {
  if (!status) return "idle";
  return STATUS_MAP[status] ?? "idle";
}
