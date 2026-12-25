import { useCallback, type Dispatch, type SetStateAction } from "react";
import { toast } from "sonner";

import {
  pauseLiveManagedPipelineRun,
  resumeLiveManagedPipelineTrigger,
} from "@/modules/pipelines/api";
import type { AssetDescriptor } from "@/modules/workspace/api";
import { updateLiveProducerState } from "@/modules/workspace/liveState";
import type { LoadState } from "@/modules/workspace/projectWorkspaceState";
import { useI18n } from "@/lib/i18n";

export function useProjectWorkspaceLiveActions({
  reload,
  setState,
}: {
  reload: () => void;
  setState: Dispatch<SetStateAction<LoadState>>;
}) {
  const { t: i18nT } = useI18n();
  const setAssetLiveState = useCallback(
    (
      asset: AssetDescriptor,
      state: NonNullable<AssetDescriptor["live"]>["state"],
    ) => {
      setState((current) => updateLiveProducerState(current, asset, state));
    },
    [setState],
  );

  return useCallback(
    async (asset: AssetDescriptor) => {
      const live = asset.live;
      if (!live) return;
      const nextState = live.state === "running" ? "pausing" : "resuming";
      const settledState = live.state === "running" ? "paused" : "running";
      setAssetLiveState(asset, nextState);
      try {
        if (live.state === "running") {
          await pauseLiveManagedPipelineRun(live.run_id);
          setAssetLiveState(asset, settledState);
          toast.success(i18nT("Live stream paused"));
        } else {
          if (!live.trigger_id) {
            setAssetLiveState(asset, live.state);
            toast.error(
              i18nT("This live stream cannot be resumed from Workspace."),
            );
            return;
          }
          await resumeLiveManagedPipelineTrigger(
            live.definition_id,
            live.trigger_id,
          );
          setAssetLiveState(asset, settledState);
          toast.success(i18nT("Live stream resumed"));
        }
        reload();
      } catch (err) {
        setAssetLiveState(asset, live.state);
        toast.error(
          err instanceof Error
            ? err.message
            : i18nT("Failed to update live stream"),
        );
      }
    },
    [i18nT, reload, setAssetLiveState],
  );
}
