import { useEffect, useState } from "react";
import { apiReadScope } from "@/api/readScope";
import { peekEntityRead } from "./entityReadCache";
import { networkEntityDetailPath, ENTITY_SUMMARY_RELATIONSHIP_LIMIT } from "./entityDetailPaths";
import { readEntityDetail } from "./entityDetailReads";
import { type NodeSummaryCardConfig } from "./nodeSummaryCard";
import type { EntityDetail } from "./entity-types";

type FetchState =
  | { status: "loading" }
  | { status: "loaded"; detail: EntityDetail }
  | { status: "error" };

/** Ignore stale responses after selection changes without cancelling a shared read. */
export function useNodeSummaryRead(
  nodeId: string,
  projectId: string,
  mode: "summary" | "connections",
  enabled = true,
): FetchState {
  const includeRelationships = mode === "connections";
  const includeMetrics = false;
  const path = networkEntityDetailPath(nodeId, projectId, {
    relationshipLimit: ENTITY_SUMMARY_RELATIONSHIP_LIMIT,
    includeRelationships,
    includeMetrics,
  });
  const key = `${apiReadScope()}:${path}`;
  const cached = enabled ? peekEntityRead<EntityDetail>(path) : undefined;
  const [state, setState] = useState<FetchState & { key: string }>({ key, status: "loading" });
  useEffect(() => {
    if (!enabled) return;
    let cancelled = false;
    const read = readEntityDetail(nodeId, projectId, {
      relationshipLimit: ENTITY_SUMMARY_RELATIONSHIP_LIMIT,
      includeRelationships,
      includeMetrics,
    });
    read.then((detail) => {
      if (!cancelled) setState({ key, status: "loaded", detail });
    }).catch(() => {
      if (!cancelled) setState({ key, status: "error" });
    });
    return () => { cancelled = true; };
  }, [enabled, includeRelationships, includeMetrics, key, nodeId, projectId]);
  return cached ? { status: "loaded", detail: cached }
    : enabled && state.key === key ? state : { status: "loading" };
}

/** Read only the extra sections that the resolved card actually displays. */
export function useNodeSummaryConnectionsRead(
  nodeId: string,
  projectId: string,
  entityType: string | null,
  card: NodeSummaryCardConfig | null,
) {
  const connections = entityType !== null && !card?.brief;
  const state = useNodeSummaryRead(nodeId, projectId, "connections", connections);
  return { state, connections };
}
