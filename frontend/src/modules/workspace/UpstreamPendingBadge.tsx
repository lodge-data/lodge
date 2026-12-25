import { LightweightTooltip } from "@/components/ui/lightweight-tooltip";
import { cn } from "@/lib/utils";
import { useI18n } from "@/lib/i18n";
import type { AssetDescriptor } from "./api";
import { useUpstreamPendingTooltip } from "./useUpstreamPendingTooltip";

/** Neutral "Upstream updating" badge for grid cards and list rows. */
export function UpstreamPendingBadge({
  asset,
}: {
  asset: Pick<AssetDescriptor, "staleness_pending_on">;
}) {
  const { t: i18nT } = useI18n();
  const tooltip = useUpstreamPendingTooltip(asset);
  return (
    <LightweightTooltip
      label={tooltip}
      className="shrink-0"
      contentClassName="max-w-[280px] whitespace-normal"
    >
      <span
        className={cn(
          "inline-flex shrink-0 items-center rounded-full border px-1.5 py-px text-caption font-medium",
          "border-sky-500/30 bg-sky-500/10 text-sky-700 dark:text-sky-300",
        )}
        data-testid="asset-upstream-pending-badge"
        aria-label={`${i18nT("Upstream updating")}: ${tooltip}`}
      >
        {i18nT("Upstream updating")}
      </span>
    </LightweightTooltip>
  );
}
