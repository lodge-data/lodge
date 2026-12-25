import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { cn } from "@/lib/utils";
import { useState } from "react";

import type { GeoTemporalSelection } from "./geoTemporal";
import type { GeoImageryFrame } from "./geoImageryLayer";
import type { GeoTimelineEvent, GeoTimelineLane } from "./geoTimelineEvents";
import { useI18n, defineText, getActiveLocale } from "@/lib/i18n";

import type { LocalizedText } from "@/lib/i18n";

const LANES: Array<{ id: GeoTimelineLane; label: LocalizedText }> = [
  { id: "state", label: defineText("State") },
  { id: "observation", label: defineText("Observations") },
  { id: "imagery", label: defineText("Imagery") },
  { id: "operation", label: defineText("Operations") },
];

const TONE_CLASS = {
  neutral: "border-slate-200 bg-slate-500",
  info: "border-sky-100 bg-sky-500",
  warning: "border-amber-100 bg-amber-500",
  critical: "border-red-100 bg-red-500",
  success: "border-emerald-100 bg-emerald-500",
} as const;

export function GeoContextTimeline({
  events,
  selection,
  loading,
  failed,
  incomplete,
  onSelect,
}: {
  events: readonly GeoTimelineEvent[];
  selection: GeoTemporalSelection;
  loading: boolean;
  failed: boolean;
  incomplete: boolean;
  onSelect: (event: GeoTimelineEvent) => void;
}) {
  const { t: i18nT } = useI18n();
  const [selectedMedia, setSelectedMedia] = useState<GeoImageryFrame | null>(
    null,
  );
  const visible = events.filter(
    (event) =>
      event.epochSeconds >= selection.startEpochSeconds &&
      event.epochSeconds <= selection.endEpochSeconds,
  );
  if (!loading && !failed && visible.length === 0) return null;
  const duration = Math.max(
    1,
    selection.endEpochSeconds - selection.startEpochSeconds,
  );
  const activeLanes = LANES.filter((lane) =>
    visible.some((event) => event.lane === lane.id),
  );
  const status = failed
    ? i18nT("Some event history is unavailable")
    : loading
      ? i18nT("Loading selected object history")
      : incomplete
        ? i18nT("Showing the 200 most recent state and operation events")
        : null;

  return (
    <div
      data-testid="geo-context-timeline"
      className="mt-1.5 border-t border-border/60 pt-1"
    >
      {status ? (
        <div className="h-4 text-right text-[9px] text-muted-foreground">
          {status}
        </div>
      ) : null}
      <div className="max-h-28 overflow-y-auto scrollbar-none">
        {activeLanes.map((lane) => (
          <div
            key={lane.id}
            className="grid grid-cols-[4.75rem_minmax(0,1fr)] items-center gap-1 py-0.5"
          >
            <span className="truncate text-right text-[9px] text-muted-foreground">
              {i18nT(lane.label)}
            </span>
            <div className="relative h-5 overflow-hidden rounded-sm bg-muted/30">
              <div className="absolute inset-x-2 top-1/2 h-px bg-border" />
              <div className="absolute inset-x-2 inset-y-0">
                {visible
                  .filter((event) => event.lane === lane.id)
                  .map((event) => {
                    const left =
                      ((event.epochSeconds - selection.startEpochSeconds) /
                        duration) *
                      100;
                    return (
                      <Tooltip key={event.id}>
                        <TooltipTrigger asChild>
                          <button
                            type="button"
                            aria-label={i18nT("{value0}: {value1}", {
                              value0: i18nT(lane.label),
                              value1: i18nT(event.label),
                            })}
                            onClick={() => {
                              onSelect(event);
                              if (event.media) setSelectedMedia(event.media);
                            }}
                            style={{
                              left: `${Math.max(0, Math.min(100, left))}%`,
                            }}
                            className={cn(
                              "absolute top-1/2 size-3.5 -translate-x-1/2 -translate-y-1/2 rounded-full border-2 shadow-sm hover:z-10 hover:scale-125 focus-visible:z-10 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                              TONE_CLASS[event.tone ?? "neutral"],
                            )}
                          />
                        </TooltipTrigger>
                        <TooltipContent side="top" className="max-w-64">
                          <div className="text-xs font-medium">
                            {i18nT(event.label)}
                          </div>
                          <div className="text-caption text-muted-foreground">
                            {i18nT(event.detail)}
                          </div>
                          <div className="text-caption tabular-nums text-muted-foreground">
                            {new Date(
                              event.epochSeconds * 1_000,
                            ).toLocaleString(getActiveLocale())}
                          </div>
                        </TooltipContent>
                      </Tooltip>
                    );
                  })}
              </div>
            </div>
          </div>
        ))}
      </div>
      <ImageryDialog
        frame={selectedMedia}
        onClose={() => setSelectedMedia(null)}
      />
    </div>
  );
}

function ImageryDialog({
  frame,
  onClose,
}: {
  frame: GeoImageryFrame | null;
  onClose: () => void;
}) {
  const { t: i18nT } = useI18n();
  const metadata = frame?.metadata;
  return (
    <Dialog open={frame !== null} onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-h-[90vh] p-3 sm:max-w-4xl">
        <DialogHeader className="pr-8">
          <DialogTitle className="truncate text-sm">
            {metadata?.caption || frame?.name || i18nT("Timeline imagery")}
          </DialogTitle>
          <DialogDescription className="sr-only">
            {i18nT("Imagery captured at this point in the replay timeline.")}
          </DialogDescription>
        </DialogHeader>
        {frame ? (
          <figure className="grid min-h-0 gap-2">
            <img
              src={frame.url}
              alt={metadata?.caption || frame.name}
              className="max-h-[70vh] w-full rounded object-contain"
            />
            <figcaption className="grid gap-1 border-t border-border pt-2 text-xs">
              <span>{metadata?.caption || frame.name}</span>
              <span className="text-caption text-muted-foreground">
                {[
                  metadata?.source_label,
                  formatCapturedAt(metadata?.captured_at),
                ]
                  .filter(Boolean)
                  .join(" · ")}
              </span>
            </figcaption>
          </figure>
        ) : null}
      </DialogContent>
    </Dialog>
  );
}

function formatCapturedAt(value: string | undefined): string | null {
  if (!value) return null;
  const date = new Date(value);
  return Number.isNaN(date.getTime())
    ? value
    : date.toLocaleString(getActiveLocale());
}
