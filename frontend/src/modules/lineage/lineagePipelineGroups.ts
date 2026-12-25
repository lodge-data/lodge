import type { AssetKind } from "@/modules/workspace/api";
import type { LineageEdge } from "./api";

const PIPELINE_KIND: AssetKind = "workflow_automation";
/** A pipeline executed the downstream asset as one of its steps. */
export const RUNS_EDGE_TYPE = "runs";

interface PipelineGrouping {
  /** Step node key to the pipeline node key it sits inside. */
  parentOf: Map<string, string>;
  /** Pipeline node key to the step node keys inside it. */
  membersOf: Map<string, string[]>;
}

/**
 * Decide which nodes sit inside which pipeline, from the recorded `runs`
 * edges. A pipeline contains every step it ran. A step run by several
 * pipelines sits inside the first by key so the layout is stable; the other
 * `runs` edges stay visible as ordinary edges. Anything without a `runs` edge,
 * including a connector that syncs on its own schedule, stays at top level.
 */
export function groupPipelineSteps(
  nodeKeys: ReadonlySet<string>,
  edges: readonly LineageEdge[],
  keyOf: (kind: AssetKind, id: string) => string,
): PipelineGrouping {
  const parentOf = new Map<string, string>();
  for (const edge of edges) {
    if (edge.edge_type !== RUNS_EDGE_TYPE) continue;
    if (edge.upstream_kind !== PIPELINE_KIND) continue;
    if (edge.downstream_kind === PIPELINE_KIND) continue;
    const pipeline = keyOf(edge.upstream_kind, edge.upstream_id);
    const step = keyOf(edge.downstream_kind, edge.downstream_id);
    if (!nodeKeys.has(pipeline) || !nodeKeys.has(step)) continue;
    const current = parentOf.get(step);
    if (current === undefined || pipeline < current) parentOf.set(step, pipeline);
  }

  const membersOf = new Map<string, string[]>();
  for (const [step, pipeline] of parentOf) {
    const members = membersOf.get(pipeline);
    if (members) members.push(step);
    else membersOf.set(pipeline, [step]);
  }
  return { parentOf, membersOf };
}
