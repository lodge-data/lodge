import { cn } from "@/lib/utils";

/**
 * Class for the element wrapping `<ReactFlow>`.
 *
 * `canvas.css` scopes every React Flow override under `.lodge-canvas`, so a
 * canvas opts into the patch-bay language by carrying this class and nothing
 * else changes globally.
 */
export function canvasSurfaceClass(options: { className?: string } = {}): string {
  return cn("lodge-canvas", options.className);
}

/**
 * Marks whether the canvas can be rewired.
 *
 * A read-only canvas hides its jacks entirely rather than showing ports the
 * operator cannot use.
 */
export function canvasSurfaceProps(connectable: boolean) {
  return { "data-connectable": connectable ? "true" : "false" } as const;
}
