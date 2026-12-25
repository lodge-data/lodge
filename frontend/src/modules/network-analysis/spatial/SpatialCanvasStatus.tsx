import { useI18n } from "@/lib/i18n";

export function SpatialCanvasStatus({
  loading,
  problem,
  replayMismatchCount,
}: {
  loading: boolean;
  problem: string | null;
  replayMismatchCount: number;
}) {
  const { t } = useI18n();
  if (loading) {
    return (
      <div className="pointer-events-none absolute inset-0 grid place-items-center text-xs text-slate-400">
        {t("Loading 3D model…")}
      </div>
    );
  }
  if (problem)
    return (
    <div className="absolute inset-0 grid place-items-center p-6 text-center text-sm text-red-300">
      {problem}
    </div>
    );
  return replayMismatchCount > 0 ? (
    <div className="pointer-events-none absolute left-1/2 top-3 -translate-x-1/2 bg-red-950/90 px-2 py-1 text-xs text-red-100 shadow-sm">
      {t("Replay geometry mismatch: {{count}} robot links could not be matched.", {
        count: replayMismatchCount,
      })}
    </div>
  ) : null;
}
