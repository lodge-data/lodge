/**
 * WebGL availability + deck.gl interaction safety helpers.
 *
 * deck.gl / luma.gl create a WebGL2 (falling back to WebGL) context the moment
 * a ``Deck`` is constructed. When the browser has hardware acceleration turned
 * off, the GPU is blocklisted, or the tab is sandboxed without GPU access, that
 * context creation fails ("Failed to create WebGL context") and leaves a black
 * canvas plus an uncaught promise rejection from the async device init. Probing
 * a throwaway canvas up front lets callers decide NOT to construct the Deck and
 * degrade gracefully (render on a canvas-2d renderer, or show a message) instead
 * of crashing.
 */

/**
 * True when the browser can create a WebGL rendering context. Creates a
 * throwaway canvas and tries ``webgl2`` then ``webgl``; returns ``false`` when
 * both yield ``null`` or when context creation throws. Safe to call in a
 * non-DOM environment (returns ``false``).
 */
export function isWebglAvailable(): boolean {
  if (typeof document === "undefined") return false;
  try {
    const canvas = document.createElement("canvas");
    const gl =
      canvas.getContext("webgl2") ??
      (canvas.getContext("webgl") as WebGLRenderingContext | null);
    if (!gl) return false;
    // Release the probe's GL context immediately instead of waiting for GC --
    // browsers cap the number of live WebGL contexts, and we do not want the
    // probe to compete with the real renderer's context.
    const loseContext = gl.getExtension?.("WEBGL_lose_context") as
      { loseContext?: () => void } | null | undefined;
    loseContext?.loseContext?.();
    return true;
  } catch {
    return false;
  }
}

/** Minimal structural view of ``deck.pickObject`` we depend on. */
export interface DeckPickTarget {
  pickObject(opts: {
    x: number;
    y: number;
    radius: number;
    layerIds: string[];
  }): { index?: number } | null | undefined;
}

/**
 * Guarded wrapper around ``deck.pickObject``. Returns the picked node index, or
 * ``-1`` when picking is not possible.
 *
 * deck.gl's ``pickObject`` throws ("deck.gl: assertion failed", ``Deck._pick``)
 * when called on a Deck whose WebGL context never initialized, which is the
 * state that occurs when hardware acceleration is off. Every interaction path
 * (hover, click, drag, context-menu) must funnel through here so a missing or
 * WebGL-less deck no-ops instead of throwing an uncaught error.
 */
export function safePickIndex(
  deck: DeckPickTarget | null | undefined,
  webglAvailable: boolean,
  opts: { x: number; y: number; radius: number; layerIds: string[] },
): number {
  if (!webglAvailable || !deck) return -1;
  const picked = deck.pickObject(opts);
  return picked && typeof picked.index === "number" ? picked.index : -1;
}
