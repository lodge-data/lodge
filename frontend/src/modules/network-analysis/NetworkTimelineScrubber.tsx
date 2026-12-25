import {
  IconCalendarTime,
  IconChevronLeft,
  IconChevronRight,
} from "@tabler/icons-react";
import { useMemo, type ReactNode } from "react";

import { Slider } from "@/components/ui/slider";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";
import { defineSourceText, useI18n, getActiveLocale } from "@/lib/i18n";

/** Mid-year instant for a year, mirroring the backend's year_probe_instant
 *  (backend/modules/ontology/tabular_mapping/valid_time.py, YEAR_PROBE_MONTH/
 *  DAY = July 1; JS months are 0-based) so a year-granular edge interval
 *  always contains its probe. Change both together. */
function yearProbeEpochSeconds(year: number): number {
  return Date.UTC(year, 6, 1) / 1000;
}

export interface NetworkTimelineScrubberProps {
  /** Epoch-second bounds observed across the loaded edges' valid windows. */
  domainStart: number;
  domainEnd: number;
  /** Current as-of instant (epoch seconds), or null for all time. */
  value: number | null;
  onChange: (asOfEpochSeconds: number | null) => void;
  activeEdgeCount: number;
  totalTimedEdgeCount: number;
}

/**
 * Bottom-center timeline control for the network graph. Stepping is by
 * year: seasons, tenures, and memberships are the dominant interval
 * shapes, and finer steps would imply precision the data rarely has.
 * Edges whose valid window excludes the chosen instant render dimmed;
 * timeless edges are unaffected.
 */
export function NetworkTimelineScrubber({
  domainStart,
  domainEnd,
  value,
  onChange,
  activeEdgeCount,
  totalTimedEdgeCount,
}: NetworkTimelineScrubberProps) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const [minYear, maxYear] = useMemo(() => {
    const start = new Date(domainStart * 1000).getUTCFullYear();
    const end = new Date(domainEnd * 1000).getUTCFullYear();
    return [start, Math.max(end, start)];
  }, [domainStart, domainEnd]);

  if (maxYear <= minYear) {
    // A single-year domain has nothing to scrub.
    return null;
  }

  const selectedYear =
    value === null ? null : new Date(value * 1000).getUTCFullYear();
  const sliderYear = selectedYear ?? maxYear;
  const midpointYear = Math.round((minYear + maxYear) / 2);
  const selectYear = (year: number) => onChange(yearProbeEpochSeconds(year));

  return (
    <div
      data-testid="network-timeline-scrubber"
      className="pointer-events-auto w-full max-w-[42rem] rounded-lg border border-border/70 bg-background/90 px-3 py-2.5 shadow-2xl backdrop-blur-md"
    >
      <div className="mb-2 flex min-w-0 items-center gap-2">
        <IconCalendarTime className="size-4 shrink-0 text-primary" />
        <span className="text-caption font-semibold text-muted-foreground">
          {i18nT("Timeline")}
        </span>
        <span className="min-w-0 flex-1 truncate text-center text-sm font-semibold tabular-nums text-foreground">
          {selectedYear === null ? i18nT("All recorded time") : selectedYear}
        </span>
        <span className="shrink-0 text-caption tabular-nums text-muted-foreground">
          {i18nRich("{value0} / {value1} links active", {
            value0: activeEdgeCount.toLocaleString(getActiveLocale()),
            value1: totalTimedEdgeCount.toLocaleString(getActiveLocale()),
          })}
        </span>
      </div>
      <div className="flex items-center gap-2.5">
        <TimelineStepButton
          label={defineSourceText("Previous year")}
          disabled={sliderYear <= minYear}
          onClick={() => selectYear(Math.max(minYear, sliderYear - 1))}
        >
          <IconChevronLeft className="size-3.5" />
        </TimelineStepButton>
        <div className="min-w-0 flex-1">
          <Slider
            min={minYear}
            max={maxYear}
            step={1}
            value={[sliderYear]}
            onValueChange={(years) => {
              const year = years[0];
              if (typeof year === "number") selectYear(year);
            }}
            aria-label={i18nT("Graph as-of year")}
            className="[&_[role=slider]]:size-5 [&_[role=slider]]:border-primary [&_[role=slider]]:shadow-md"
          />
          <div className="mt-1 flex justify-between text-[9px] tabular-nums text-muted-foreground">
            <span>{minYear}</span>
            <span>{midpointYear}</span>
            <span>{maxYear}</span>
          </div>
        </div>
        <TimelineStepButton
          label={defineSourceText("Next year")}
          disabled={sliderYear >= maxYear}
          onClick={() => selectYear(Math.min(maxYear, sliderYear + 1))}
        >
          <IconChevronRight className="size-3.5" />
        </TimelineStepButton>
        <button
          type="button"
          onClick={() => onChange(null)}
          aria-pressed={value === null}
          className={cn(
            "h-7 shrink-0 rounded border px-2 text-caption font-medium transition-colors",
            value === null
              ? "selection-glass font-medium text-foreground"
              : "border-border text-muted-foreground hover:bg-surface-hover hover:text-foreground",
          )}
        >
          {i18nT("All time")}
        </button>
      </div>
    </div>
  );
}

function TimelineStepButton({
  label,
  disabled,
  onClick,
  children,
}: {
  label: string;
  disabled: boolean;
  onClick: () => void;
  children: ReactNode;
}) {
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <button
          type="button"
          aria-label={label}
          disabled={disabled}
          onClick={onClick}
          className="grid size-7 shrink-0 place-items-center rounded border border-border text-muted-foreground transition-colors hover:bg-surface-hover hover:text-foreground disabled:pointer-events-none disabled:opacity-35"
        >
          {children}
        </button>
      </TooltipTrigger>
      <TooltipContent side="top">{label}</TooltipContent>
    </Tooltip>
  );
}
