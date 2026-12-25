/**
 * Auto-fit trigger logic for the GPU network canvas, extracted as a pure
 * function so the fit conditions can be unit-tested without a WebGL canvas.
 *
 * The camera auto-fits to the node bounds when either:
 * - the fit token changed: a real graph (re)load or an explicit "fit to
 *   view" request, OR
 * - the container size just became measurable (a 0/1px canvas grew to a real
 *   size). The graph frequently mounts before layout settles, so the first fit
 *   runs against a 1x1 canvas; this clause re-fits once the real size arrives.
 *
 * It deliberately does NOT fit on an ordinary resize (a size that was already
 * real and merely changed), so window or container resizes never yank the camera
 * away from where the user panned or zoomed.
 */
export interface FitViewRecord {
  fitToken: number;
  width: number;
  height: number;
}

export interface FitViewSize {
  width: number;
  height: number;
}

export function shouldFitView(
  lastFit: FitViewRecord | null,
  fitToken: number,
  size: FitViewSize,
): boolean {
  const dataChanged = !lastFit || lastFit.fitToken !== fitToken;
  const sizeBecameAvailable =
    lastFit !== null &&
    (lastFit.width <= 1 || lastFit.height <= 1) &&
    size.width > 1 &&
    size.height > 1;
  return dataChanged || sizeBecameAvailable;
}
