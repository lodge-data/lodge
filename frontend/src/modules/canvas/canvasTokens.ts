/** Shared vocabulary for Lodge's graph canvases.
 *
 * Automation, lineage, and operations effects all draw the same thing: typed
 * things joined by directed flow. They therefore share one visual language --
 * a "patch bay", where every node carries a kind-coloured rail on its leading
 * edge and connections dock into that rail through squared jacks.
 *
 * A tone names what a node *is*, never what colour it should be. Concrete
 * colours resolve from CSS custom properties in `canvas.css`, so a tenant that
 * rebrands Lodge (see the per-tenant branding settings) recolours every canvas
 * with it.
 */

export const CANVAS_TONES = [
  "primary",
  "action",
  "neutral",
  "success",
  "warning",
  "danger",
] as const;

export type CanvasTone = (typeof CANVAS_TONES)[number];

/** Status of the thing a node stands for, independent of its tone. */
export type CanvasStatus =
  | "idle"
  | "ready"
  | "running"
  | "succeeded"
  | "failed"
  | "blocked"
  | "skipped";

const STATUS_TONE: Record<CanvasStatus, CanvasTone> = {
  idle: "neutral",
  ready: "primary",
  running: "primary",
  succeeded: "success",
  failed: "danger",
  blocked: "warning",
  skipped: "neutral",
};

export function toneForStatus(status: CanvasStatus | null | undefined): CanvasTone {
  return status ? STATUS_TONE[status] : "neutral";
}

/** Type hues, matching the `--canvas-hue-*` variables in `canvas.css`.
 *
 * A tone says what role a node plays; a hue says what kind of thing it is.
 * The rail carries the hue, so a datatable is the same colour on every canvas
 * it appears on. */
export const CANVAS_HUES = [
  "slate",
  "sky",
  "cyan",
  "teal",
  "emerald",
  "green",
  "yellow",
  "amber",
  "orange",
  "rose",
  "fuchsia",
  "purple",
  "violet",
  "indigo",
  "blue",
] as const;

export type CanvasHue = (typeof CANVAS_HUES)[number];

const HUE_SET: ReadonlySet<string> = new Set(CANVAS_HUES);

/** CSS value for a hue, or undefined when the name is not one we define. */
export function hueColor(hue: string | null | undefined): string | undefined {
  return hue && HUE_SET.has(hue) ? `var(--canvas-hue-${hue})` : undefined;
}

/** Node geometry. Exported so layout code and the node shell cannot disagree
 *  about how much room a node occupies. */
export const CANVAS_NODE_WIDTH = 320;
export const CANVAS_RAIL_WIDTH = 3;
