import type { RefObject } from "react";

import { useI18n } from "@/lib/i18n";
import { SpatialCanvasStatus } from "./SpatialCanvasStatus";

export function SpatialCanvasSurface({
  hostRef,
  loading,
  problem,
  replayMismatchCount,
}: {
  hostRef: RefObject<HTMLDivElement | null>;
  loading: boolean;
  problem: string | null;
  replayMismatchCount: number;
}) {
  const { t: i18nT } = useI18n();
  return (
    <div className="absolute inset-0 bg-[#09111d]">
      <div ref={hostRef} className="absolute inset-0 touch-none" aria-label={i18nT("Interactive spatial model")} />
      <SpatialCanvasStatus loading={loading} problem={problem} replayMismatchCount={replayMismatchCount} />
    </div>
  );
}
