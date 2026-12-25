import type {
  ManagedPipelineRunNodeRead,
  ManagedPipelineRunRead,
} from "./managedPipelineRunsApi";

const OUTSIDE_PARTIAL_SCOPE_REASON = "outside partial run scope";

export function isOutsidePartialScopePlaceholder(
  node: ManagedPipelineRunNodeRead,
): boolean {
  return (
    node.status === "skipped" &&
    node.skipped_reason === OUTSIDE_PARTIAL_SCOPE_REASON
  );
}

export function displayRunNodesByKey(
  runs: ManagedPipelineRunRead[],
): Map<string, ManagedPipelineRunNodeRead> {
  const nodesByKey = new Map<string, ManagedPipelineRunNodeRead>();
  for (const run of runs) {
    for (const node of run.nodes ?? []) {
      if (nodesByKey.has(node.node_key)) continue;
      if (isOutsidePartialScopePlaceholder(node)) continue;
      nodesByKey.set(node.node_key, node);
    }
  }
  return nodesByKey;
}
