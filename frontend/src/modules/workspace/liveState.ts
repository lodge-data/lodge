import type { AssetDescriptor } from "./api";
import type { LoadState } from "./projectWorkspaceState";

export type AssetLiveState = NonNullable<AssetDescriptor["live"]>["state"];

export function updateLiveProducerState(
  current: LoadState,
  asset: AssetDescriptor,
  state: AssetLiveState,
): LoadState {
  const live = asset.live;
  if (!live || current.status !== "ready") return current;
  const triggerId = live.trigger_id;
  const runId = live.run_id;
  const updateAsset = (row: AssetDescriptor): AssetDescriptor => {
    if (!row.live) return row;
    const sameLiveProducer =
      (triggerId !== null && row.live.trigger_id === triggerId) ||
      row.live.run_id === runId;
    if (!sameLiveProducer) return row;
    return { ...row, live: { ...row.live, state } };
  };
  return {
    ...current,
    assets: current.assets.map(updateAsset),
    data: {
      ...current.data,
      assets: current.data.assets.map(updateAsset),
    },
  };
}
