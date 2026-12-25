import type { SpatialComparison } from "./spatialComparison";
import { useI18n } from "@/lib/i18n";
import { getActiveLocale } from "@/lib/i18n";

export function SpatialComparisonBanner({
  branchName,
  baselineEpochSeconds,
  candidateEpochSeconds,
  baselineLabel,
  baselineContentHash,
  loading,
  comparison,
}: {
  branchName: string;
  baselineEpochSeconds: number;
  candidateEpochSeconds: number;
  baselineLabel?: string | null;
  baselineContentHash?: string | null;
  loading: boolean;
  comparison: SpatialComparison | null;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  return (
    <div className="absolute right-12 top-12 z-20 max-w-[min(28rem,calc(100%-4rem))] border border-white/15 bg-zinc-950/95 px-2 py-1.5 text-caption text-zinc-200 shadow-xl">
      <div className="flex min-w-0 items-center gap-2">
        <span className="truncate font-medium">
          {baselineLabel ??
            i18nT("{value0} comparison", { value0: branchName })}
        </span>
        <span className="shrink-0 text-zinc-400">
          {new Date(baselineEpochSeconds * 1000).toLocaleTimeString(
            getActiveLocale(),
          )}{" "}
          →{" "}
          {new Date(candidateEpochSeconds * 1000).toLocaleTimeString(
            getActiveLocale(),
          )}
        </span>
      </div>
      {baselineContentHash ? (
        <div
          className="mt-0.5 truncate text-zinc-500"
          title={baselineContentHash}
        >
          {i18nRich("Verified snapshot {value0} …", {
            value0: baselineContentHash.slice(0, 12),
          })}
        </div>
      ) : null}
      <div className="mt-0.5 flex flex-wrap gap-x-3 text-zinc-400">
        {loading ? (
          <span>{i18nT("Loading candidate…")}</span>
        ) : comparison ? (
          <>
            <span>
              {i18nRich("{value0} moved", {
                value0: comparison.movements.length,
              })}
            </span>
            <span>
              {i18nRich("{value0} appeared", {
                value0: comparison.appeared.length,
              })}
            </span>
            <span>
              {i18nRich("{value0} disappeared", {
                value0: comparison.disappeared.length,
              })}
            </span>
            <span>
              {i18nRich("max {value0} m", {
                value0: comparison.maximumDistanceM.toFixed(2),
              })}
            </span>
          </>
        ) : null}
      </div>
    </div>
  );
}
