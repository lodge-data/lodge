import { useI18n } from "@/lib/i18n";
import type { AssetDescriptor } from "./api";

/** Plain-language explanation of ``upstream_pending``, naming the step
 * that must run first when the server could name it. */
export function useUpstreamPendingTooltip(
  asset: Pick<AssetDescriptor, "staleness_pending_on">,
): string {
  const { t: i18nT } = useI18n();
  const step = asset.staleness_pending_on?.name;
  return step
    ? i18nT(
        "Newer data is on its way. {value0} needs to update first, then this will need a refresh.",
        { value0: step },
      )
    : i18nT(
        "Newer data is on its way. An earlier step needs to update first, then this will need a refresh.",
      );
}
