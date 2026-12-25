/**
 * A signature of the DRAWN SET, for deciding when to refit the camera.
 *
 * The canvas fits only on a fit token or its first real size, because viewport
 * streaming swaps the node array constantly and recentring on that would yank
 * the camera mid-pan. That guard also meant narrowing to a subset never
 * reframed: the camera stayed on the whole graph's extent, so a few hundred
 * surviving nodes showed as one dot and an edge leaving the screen.
 *
 * This is built from what an OPERATOR changes and deliberately NOT from node
 * identity or count, which is what keeps streaming out of it: a viewport fetch
 * changes which nodes are loaded without changing any input here.
 */
export interface VisibleSubsetInputs {
  minMentionCount: number;
  entityTypes: readonly string[];
  relationshipTypes: readonly string[];
  showIsolatedNodes: boolean;
  /** How many nodes the filters currently hide. Moves when a filter admits or
   *  excludes nodes, and does not move when streaming loads more of them. */
  hiddenCount: number;
}

export function visibleSubsetSignature(inputs: VisibleSubsetInputs): string {
  return [
    inputs.minMentionCount,
    [...inputs.entityTypes].sort().join(","),
    [...inputs.relationshipTypes].sort().join(","),
    inputs.showIsolatedNodes ? "iso" : "no-iso",
    inputs.hiddenCount,
  ].join("|");
}
