import { useI18n } from "@/lib/i18n";
import type { SpatialDisplayMode } from "./spatialCanvasTypes";

export function SpatialEmptyWorldStatus({
  displayMode,
  error,
  live,
  loading,
  placementCount,
  playheadEpochSeconds,
  replaying,
  onGoLive,
}: {
  displayMode: SpatialDisplayMode | "split";
  error: string | null;
  live: boolean;
  loading: boolean;
  placementCount: number;
  playheadEpochSeconds: number;
  replaying: boolean;
  onGoLive: () => void;
}) {
  const { t: i18nT, formatDateTime } = useI18n();
  if (
    loading ||
    error ||
    replaying ||
    placementCount > 0 ||
    (displayMode !== "reconstruction" && displayMode !== "split")
  ) {
    return null;
  }

  const worldTime = formatDateTime(new Date(playheadEpochSeconds * 1_000));
  return (
    <div className="absolute inset-0 z-10 grid place-items-center bg-slate-950/45 px-6 text-center">
      <div className="max-w-sm border border-slate-700 bg-slate-950/95 px-3 py-2 shadow-lg">
        <div className="text-sm font-medium text-slate-100">
          {i18nT("No reconstructed entities at this world time")}
        </div>
        <div className="mt-1 text-xs text-slate-400">{worldTime}</div>
        {!live ? (
          <button
            type="button"
            className="mt-2 border border-slate-600 bg-slate-900 px-2 py-1 text-xs text-slate-100 hover:bg-slate-800 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-400"
            onClick={onGoLive}
          >
            {i18nT("Return to live")}
          </button>
        ) : null}
      </div>
    </div>
  );
}
