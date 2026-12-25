/**
 * What covers the map before it draws anything: a bare spinner, the empty or
 * preparing notice, or nothing.
 *
 * While the view is being built, the building notice holds the space through
 * every status poll, whatever the poll answers. The loader reports a build two
 * ways: a "still building" response leaves no graph, and a stale response
 * arrives as a graph that may hold no nodes yet. Gating the notice on
 * ``!loading``, or on whether a graph object exists, swapped it each poll for a
 * bare spinner or for "nothing here is on the map", so the pane flashed for as
 * long as the build ran.
 *
 * ``graphNodeCount`` is null when no graph has arrived.
 */
export function geoPendingOverlay({
  graphNodeCount,
  loading,
  preparing,
}: {
  graphNodeCount: number | null;
  loading: boolean;
  preparing: boolean;
}): { spinner: boolean; missing: boolean } {
  if (graphNodeCount !== null && graphNodeCount > 0) {
    return { spinner: false, missing: false };
  }
  if (preparing) return { spinner: false, missing: true };
  // A fresh graph with no nodes is an answer: the placement notices explain it.
  if (graphNodeCount !== null) return { spinner: false, missing: false };
  return { spinner: loading, missing: !loading };
}
