import { useEffect, useState } from "react";
import { apiReadScope } from "@/api/readScope";
import { entityRead, peekEntityRead } from "./entityReadCache";
import { networkEntityBriefPath } from "./entityDetailPaths";
import type { EntityBrief } from "./entity-types";
import type { NodeSummaryCardBrief } from "./nodeSummaryCard";

export type NodeSummaryBriefReadState =
  | { status: "loading" }
  | { status: "loaded"; brief: EntityBrief }
  | { status: "error" };

/** One governed brief supplies the card body and its complete visible-link count. */
export function useNodeSummaryBriefRead(
  nodeId: string,
  projectId: string,
  config: NodeSummaryCardBrief | undefined,
): NodeSummaryBriefReadState {
  const path = config ? networkEntityBriefPath(nodeId, projectId, {
    scoreProperty: config.score_property,
    signalDays: config.signal_days,
    glanceProperties: config.glance_properties,
  }) : null;
  const key = `${apiReadScope()}:${path ?? "disabled"}`;
  const cached = path ? peekEntityRead<EntityBrief>(path) : undefined;
  const [state, setState] = useState<{key: string} & NodeSummaryBriefReadState>({key, status:"loading"});
  if (state.key !== key) setState({key, status:"loading"});
  useEffect(() => {
    if (!path) return;
    let cancelled = false;
    entityRead<EntityBrief>(path).then((brief) => {
      if (!cancelled) setState({key, status:"loaded", brief});
    }).catch(() => {
      if (!cancelled) setState({key, status:"error"});
    });
    return () => {cancelled = true;};
  }, [key, path]);
  return cached ? {status:"loaded", brief:cached}
    : state.key === key ? state : {status:"loading"};
}
