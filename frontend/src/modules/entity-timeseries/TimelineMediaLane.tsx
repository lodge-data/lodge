import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { useI18n } from "@/lib/i18n";

import type { TimelineMediaMarker } from "./timelineMedia";
import { formatAtUnit, type TimeUnit } from "./timelineScale";
import { ratioOf, type TimeWindow } from "./timelineViewport";

/**
 * Attached media, positioned at the instant it was captured.
 *
 * Evidence is only meaningful next to the values it explains. Clicking one
 * moves the playhead to that instant, so "what did this look like when the
 * photograph was taken" is one click rather than a hunt along the track.
 */
export function TimelineMediaLane({
  markers,
  window,
  unit,
  projectId,
  onSelect,
}: {
  markers: TimelineMediaMarker[];
  window: TimeWindow;
  unit: TimeUnit;
  projectId: string | null;
  onSelect: (epochSeconds: number) => void;
}) {
  const { t: i18nT } = useI18n();
  if (markers.length === 0 || !projectId) return null;
  return (
    <div
      data-testid="timeline-media-lane"
      aria-label={i18nT("Attached media")}
      className="relative mt-1 h-6"
    >
      {markers.map((marker) => {
        const ratio = ratioOf(marker.epochSeconds, window);
        if (ratio < 0 || ratio > 1) return null;
        return (
          <Tooltip key={marker.id}>
            <TooltipTrigger asChild>
              <button
                type="button"
                onClick={() => onSelect(marker.epochSeconds)}
                aria-label={i18nT("{caption}, {time}", {
                  caption: i18nT(marker.caption),
                  time: formatAtUnit(marker.epochSeconds, unit),
                })}
                style={{ left: `${ratio * 100}%` }}
                className="absolute top-0 -translate-x-1/2 overflow-hidden rounded-sm border border-primary/60 bg-background shadow-sm transition-transform hover:z-10 hover:scale-125 focus-visible:z-10 focus-visible:scale-125 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
              >
                {marker.kind === "image" ? (
                  <img
                    src={marker.url}
                    alt=""
                    loading="lazy"
                    className="size-5 object-cover"
                  />
                ) : (
                  <span className="grid size-5 place-items-center bg-primary/10 text-[8px] font-semibold uppercase text-primary">
                    {marker.kind === "video" ? i18nT("vid") : i18nT("doc")}
                  </span>
                )}
              </button>
            </TooltipTrigger>
            <TooltipContent side="top">
              <div className="text-xs font-medium">{i18nT(marker.caption)}</div>
              <div className="text-caption text-muted-foreground">
                {[marker.sourceLabel, formatAtUnit(marker.epochSeconds, unit)]
                  .filter(Boolean)
                  .join(" · ")}
              </div>
            </TooltipContent>
          </Tooltip>
        );
      })}
    </div>
  );
}
