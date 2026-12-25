/**
 * URL-backed wrapper around ``NetworkSurface`` for the ``/network``
 * route. The surface is controlled — this component reads/writes the
 * graph list from/to search params so back/forward survives without
 * extra syncing. The chat morphing workspace mounts the same surface
 * with state driven by ``initialData`` + ``pushSnapshot`` instead.
 *
 * Per-pane view mode needs no wiring here on purpose: it rides on the
 * pane's own source descriptor, so ``handleSourceChangeAt`` already
 * commits it and ``graphsUrl`` already encodes it into that slot's
 * token. Do not add a parallel ``v0..v3`` param family — the pane
 * array is compacted on parse, so index-aligned families desync from
 * the panes they describe the moment one slot fails to decode.
 */

import { useCallback, useMemo } from "react";
import { useSearchParams } from "react-router-dom";
import { NetworkWorkspace } from "@/modules/research-agent/workspaces/NetworkWorkspace";
import type { NetworkSourceSelection } from "./DatasetSwitcher";
import {
  parseGraphsFromParams,
  writeGraphsToParams,
} from "./graphsUrl";
import { networkViewInitialData } from "./networkViewInitialData";

export function NetworkView() {
  const [searchParams, setSearchParams] = useSearchParams();
  const graphs = useMemo(
    () => parseGraphsFromParams(searchParams),
    [searchParams],
  );
  const workspaceId = searchParams.get("workspace");
  const initialData = useMemo<Record<string, unknown>>(
    () => networkViewInitialData(graphs, workspaceId),
    [graphs, workspaceId],
  );
  const mirrorSnapshotToUrl = useCallback(
    (snapshot: Record<string, unknown>) => {
      const nextGraphs = Array.isArray(snapshot.graphs)
        ? (snapshot.graphs as NetworkSourceSelection[])
        : graphs;
      const next = new URLSearchParams(writeGraphsToParams(nextGraphs));
      const nextWorkspaceId = snapshot.workspace_id;
      if (typeof nextWorkspaceId === "string") {
        next.set("workspace", nextWorkspaceId);
      }
      setSearchParams(next, { replace: true });
    },
    [graphs, setSearchParams],
  );

  return (
    <NetworkWorkspace
      key={workspaceId ?? "new-network-workspace"}
      initialData={initialData}
      pushSnapshot={mirrorSnapshotToUrl}
    />
  );
}
