import {
  ShellPlayerPauseIcon,
  ShellPlayerPlayIcon,
} from "@/components/layout/ShellIcons";
import { Button } from "@/components/ui/button";
import { LightweightTooltip } from "@/components/ui/lightweight-tooltip";
import type { AssetDescriptor } from "./api";
import { defineSourceText, useI18n } from "@/lib/i18n";

export function LiveAssetButton({
  asset,
  onToggle,
}: {
  asset: AssetDescriptor;
  onToggle?: (asset: AssetDescriptor) => Promise<void> | void;
}) {
  const { t: i18nT } = useI18n();
  const live = asset.live;
  if (!live || !onToggle) return null;

  const running = live.state === "running" || live.state === "pausing";
  const pending = live.state === "pausing" || live.state === "resuming";
  const label =
    live.state === "running" || live.state === "pausing"
      ? defineSourceText("Pause live")
      : defineSourceText("Resume live");
  const visibleState =
    live.state === "pausing"
      ? "Pausing"
      : live.state === "resuming"
        ? "Resuming"
        : running
          ? "Live"
          : "Paused";
  const Icon = running ? ShellPlayerPauseIcon : ShellPlayerPlayIcon;
  const tooltip = running
    ? defineSourceText("Pause {value0}. This stops the live source feeding this asset.", { value0: live.pipeline_name })
    : defineSourceText("Resume {value0}. This starts the live source again.", { value0: live.pipeline_name });
  return (
    <LightweightTooltip
      label={tooltip}
      contentClassName="max-w-[280px] whitespace-normal"
    >
      <Button
        type="button"
        variant={running ? "secondary" : "outline"}
        size="sm"
        disabled={pending}
        aria-busy={pending || undefined}
        onClick={(event) => {
          event.stopPropagation();
          void onToggle(asset);
        }}
        aria-label={i18nT("{value0}: {value1}", {
          value0: label,
          value1: asset.name,
        })}
        data-testid="asset-live-toggle"
        className="h-7 min-w-[76px] shrink-0 gap-1 px-2 text-caption"
      >
        <Icon className="h-3.5 w-3.5" />
        {visibleState}
      </Button>
    </LightweightTooltip>
  );
}
