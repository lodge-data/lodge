import {
  IconChevronDown,
  IconChevronUp,
  IconCalendarTime,
  IconBroadcast,
  IconPlayerPauseFilled,
  IconPlayerPlayFilled,
  IconPlayerSkipBackFilled,
  IconX,
} from "@tabler/icons-react";
import type { ReactNode } from "react";
import { GeoTemporalWindowPicker } from "./GeoTemporalWindowPicker";

import { Slider } from "@/components/ui/slider";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";

import { GEO_TEMPORAL_MAX_WINDOW_SECONDS, GEO_TEMPORAL_RATES, type GeoTemporalRate } from "./geoTemporal";
import type { GeoTemporalControllerState } from "./useGeoTemporalController";
import { GeoIncidentLane } from "./GeoIncidentLane";
import type { GeoAlert, UseGeoAlertsResult } from "./useGeoAlerts";
import type { OperationalMapLiveStatus } from "./useOperationalMapLive";
import { GeoContextTimeline } from "./GeoContextTimeline";
import type { GeoTimelineEvent } from "./geoTimelineEvents";
import {
  defineText,
  defineSourceText,
  useI18n,
  getActiveLocale,
} from "@/lib/i18n";
import type { LocalizedText } from "@/lib/i18n";

const RATE_LABELS: Record<GeoTemporalRate, LocalizedText> = {
  1: defineText("real time"),
  10: defineText("10 s/s"),
  60: defineText("1 min/s"),
  600: defineText("10 min/s"),
  3600: defineText("1 hr/s"),
  21600: defineText("6 hr/s"),
  86400: defineText("1 day/s"),
  604800: defineText("1 wk/s"),
  2592000: defineText("30 d/s"),
  7884000: defineText("3 mo/s"),
};

const INSTANT_FORMAT = new Intl.DateTimeFormat(getActiveLocale(), {
  month: "short",
  day: "numeric",
  hour: "numeric",
  minute: "2-digit",
  second: "2-digit",
});

const BOUND_FORMAT = new Intl.DateTimeFormat(getActiveLocale(), {
  month: "short",
  day: "numeric",
  hour: "numeric",
  minute: "2-digit",
});

// Windows measured in years label instants by date and bounds by month: the
// year is the load-bearing digit there, and clock seconds are noise.
const YEAR_SCALE_WINDOW_SECONDS = 300 * 86_400;

const YEAR_INSTANT_FORMAT = new Intl.DateTimeFormat(getActiveLocale(), {
  year: "numeric",
  month: "short",
  day: "numeric",
});

const YEAR_BOUND_FORMAT = new Intl.DateTimeFormat(getActiveLocale(), {
  year: "numeric",
  month: "short",
});

function formatInstant(epochSeconds: number, windowSeconds: number): string {
  const format =
    windowSeconds >= YEAR_SCALE_WINDOW_SECONDS
      ? YEAR_INSTANT_FORMAT
      : INSTANT_FORMAT;
  return format.format(new Date(epochSeconds * 1_000));
}

function formatBound(epochSeconds: number, windowSeconds: number): string {
  const format =
    windowSeconds >= YEAR_SCALE_WINDOW_SECONDS
      ? YEAR_BOUND_FORMAT
      : BOUND_FORMAT;
  return format.format(new Date(epochSeconds * 1_000));
}

const EMPTY_INCIDENTS: UseGeoAlertsResult = {
  alerts: [],
  off_map: [],
  total: 0,
  truncated: false,
  cap: 0,
  loading: false,
  failed: false,
  refresh: () => undefined,
};

/** Shared world-time control. View adapters supply their own event lanes. */
export function WorldTimeController({
  controller,
  allTime = null,
  incidents = EMPTY_INCIDENTS,
  onSelectIncident = () => undefined,
  contextEvents = [],
  contextEventsLoading = false,
  contextEventsFailed = false,
  contextEventsIncomplete = false,
  onSelectContextEvent = () => undefined,
  liveStatus = "disabled",
  currentStateLabel = defineSourceText("Sites current"),
  currentStateDescription = defineSourceText("Facility placement reflects current resolved properties. Tracks, incidents, and operating state follow replay time."),
  collapsed,
  onCollapsedChange,
}: {
  controller: GeoTemporalControllerState;
  /** All-time replay toggle: when supplied, the map can opt out of
   *  valid-time filtering entirely. Null hides the control (spatial and
   *  sensor views, where every mark is always current). */
  allTime?: { active: boolean; onChange: (active: boolean) => void } | null;
  incidents?: UseGeoAlertsResult;
  onSelectIncident?: (incident: GeoAlert) => void;
  contextEvents?: readonly GeoTimelineEvent[];
  contextEventsLoading?: boolean;
  contextEventsFailed?: boolean;
  contextEventsIncomplete?: boolean;
  onSelectContextEvent?: (event: GeoTimelineEvent) => void;
  liveStatus?: OperationalMapLiveStatus;
  currentStateLabel?: string;
  currentStateDescription?: string;
  collapsed: boolean;
  onCollapsedChange: (collapsed: boolean) => void;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const { selection } = controller;
  const windowSeconds = selection.endEpochSeconds - selection.startEpochSeconds;
  const canReplay = windowSeconds > 0 && windowSeconds <= GEO_TEMPORAL_MAX_WINDOW_SECONDS;
  return (
    <div
      data-testid="geo-temporal-controller"
      className="pointer-events-auto w-full max-w-[42rem] rounded-md border border-border/70 bg-background/92 px-2.5 py-2 shadow-2xl backdrop-blur-md"
    >
      <div className="flex min-w-0 items-center gap-1.5">
        {controller.simulation ? (
          <span className="max-w-40 shrink-0 truncate border border-sky-500/60 bg-sky-500/10 px-1.5 py-1 text-caption font-semibold text-sky-400">
            {i18nRich("Simulation · {value0}", {
              value0: controller.simulation.label,
            })}
          </span>
        ) : null}
        <TemporalIconButton
          label={defineSourceText("Restart replay")}
          onClick={controller.restart}
          disabled={!canReplay}
        >
          <IconPlayerSkipBackFilled className="size-3.5" />
        </TemporalIconButton>
        <TemporalIconButton
          label={controller.playing ? defineSourceText("Pause replay") : defineSourceText("Play replay")}
          pressed={controller.playing}
          onClick={controller.togglePlayback}
          disabled={!canReplay}
        >
          {controller.playing ? (
            <IconPlayerPauseFilled className="size-3.5" />
          ) : (
            <IconPlayerPlayFilled className="size-3.5" />
          )}
        </TemporalIconButton>
        <span className="min-w-0 flex-1 truncate text-center text-xs font-semibold tabular-nums text-foreground">
          {allTime?.active
            ? i18nT("All time")
            : formatInstant(
                selection.playheadEpochSeconds,
                selection.endEpochSeconds - selection.startEpochSeconds,
              )}
        </span>
        <select
          aria-label={i18nT("Replay speed")}
          value={selection.rate}
          onChange={(event) =>
            controller.setRate(Number(event.target.value) as GeoTemporalRate)
          }
          className="h-7 w-[5.5rem] shrink-0 rounded border border-border bg-background px-1.5 text-caption tabular-nums text-foreground outline-none focus-visible:ring-1 focus-visible:ring-ring"
        >
          {GEO_TEMPORAL_RATES.map((rate) => (
            <option key={rate} value={rate}>
              {i18nT(RATE_LABELS[rate])}
            </option>
          ))}
        </select>
        {controller.simulation ? null : (
          <GeoTemporalWindowPicker controller={controller} />
        )}
        {allTime ? (
          <Tooltip>
            <TooltipTrigger asChild>
              <button
                type="button"
                aria-pressed={allTime.active}
                aria-label={
                  allTime.active
                    ? i18nT("Return to replay time")
                    : i18nT("Show all time at once")
                }
                onClick={() => allTime.onChange(!allTime.active)}
                className={cn(
                  "flex h-7 shrink-0 items-center gap-1 rounded border px-1.5 text-caption font-medium focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring",
                  allTime.active
                    ? "border-amber-500/60 text-amber-500"
                    : "border-border text-muted-foreground hover:bg-surface-hover hover:text-foreground",
                )}
              >
                <IconCalendarTime className="size-3.5" />
                {i18nRich("All time")}
              </button>
            </TooltipTrigger>
            <TooltipContent side="top">
              {allTime.active
                ? i18nT(
                    "Every entity is shown whatever its dates. Scrubbing returns to replay.",
                  )
                : i18nT("Show every entity at once, ignoring the playhead")}
            </TooltipContent>
          </Tooltip>
        ) : null}
        <Tooltip>
          <TooltipTrigger asChild>
            <button
              type="button"
              aria-label={
                controller.simulation
                  ? i18nT("Exit simulation")
                  : controller.live
                    ? i18nT("View is live")
                    : i18nT("Go to live time")
              }
              onClick={
                controller.simulation
                  ? controller.exitSimulation
                  : controller.goLive
              }
              className={cn(
                "flex h-7 shrink-0 items-center gap-1 rounded border px-1.5 text-caption font-medium focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring",
                controller.simulation
                  ? "border-sky-500/60 text-sky-400"
                  : controller.live &&
                      (liveStatus === "live" || liveStatus === "disabled")
                    ? "border-emerald-500/60 text-emerald-500"
                    : "border-border text-muted-foreground hover:bg-surface-hover hover:text-foreground",
              )}
            >
              {controller.simulation ? (
                <IconX className="size-3.5" />
              ) : (
                <IconBroadcast className="size-3.5" />
              )}
              {controller.simulation
                ? i18nT("Exit")
                : controller.live
                  ? liveStatus === "live" || liveStatus === "disabled"
                    ? i18nT("Live")
                    : i18nT("Linking")
                  : controller.bufferedLiveUpdates > 0
                    ? i18nT("{value0} new", {
                        value0: controller.bufferedLiveUpdates,
                      })
                    : i18nT("Live")}
            </button>
          </TooltipTrigger>
          <TooltipContent side="top">
            {controller.simulation
              ? i18nT(
                  "Return to the exact map state from before this non-mutating simulation",
                )
              : controller.live
                ? liveStatus === "live"
                  ? i18nT("Following committed project updates")
                  : liveStatus === "disabled"
                    ? i18nT("At the current world time")
                    : i18nT("Connecting to project updates")
                : i18nT("Return to now and apply buffered updates")}
          </TooltipContent>
        </Tooltip>
        <TemporalIconButton
          label={collapsed ? defineSourceText("Expand timeline") : defineSourceText("Collapse timeline")}
          pressed={!collapsed}
          onClick={() => onCollapsedChange(!collapsed)}
        >
          {collapsed ? (
            <IconChevronUp className="size-3.5" />
          ) : (
            <IconChevronDown className="size-3.5" />
          )}
        </TemporalIconButton>
      </div>
      {!collapsed ? (
        <>
          <GeoIncidentLane
            incidents={incidents}
            selection={selection}
            onSelect={(incident) => {
              const detectedAt = Date.parse(incident.created_at ?? "") / 1_000;
              if (Number.isFinite(detectedAt))
                controller.setPlayhead(detectedAt);
              onSelectIncident(incident);
            }}
          />
          <GeoContextTimeline
            events={contextEvents}
            selection={selection}
            loading={contextEventsLoading}
            failed={contextEventsFailed}
            incomplete={contextEventsIncomplete}
            onSelect={onSelectContextEvent}
          />
          {selection.startEpochSeconds === selection.endEpochSeconds ? (
            <div
              className="mt-0.5 flex h-4 items-center justify-center"
              role="img"
              aria-label={i18nT("World replay time")}
            >
              <span className="size-2 rounded-full bg-primary" />
            </div>
          ) : (
            <Slider
            disabled={!canReplay}
            min={selection.startEpochSeconds}
            max={selection.endEpochSeconds}
            step={1}
            value={[selection.playheadEpochSeconds]}
            onValueChange={(values) => {
              const value = values[0];
              if (typeof value === "number") controller.setPlayhead(value);
            }}
            aria-label={i18nT("World replay time")}
            className="mt-0.5 [&_[role=slider]]:size-4 [&_[role=slider]]:border-primary"
            />
          )}
          <div className="mt-1 flex justify-between gap-2 text-[9px] tabular-nums text-muted-foreground">
            <span className="truncate">
              {formatBound(
                selection.startEpochSeconds,
                selection.endEpochSeconds - selection.startEpochSeconds,
              )}
            </span>
            <Tooltip>
              <TooltipTrigger asChild>
                <span
                  tabIndex={0}
                  className="shrink-0 cursor-help rounded px-1 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
                >
                  {controller.simulation
                    ? i18nT("Projected state")
                    : currentStateLabel}
                </span>
              </TooltipTrigger>
              <TooltipContent side="top" className="max-w-64">
                {controller.simulation
                  ? i18nT(
                      "The playhead drives the complete proposed operating day. No project state is changed until an action is approved and executed.",
                    )
                  : currentStateDescription}
              </TooltipContent>
            </Tooltip>
            <span className="truncate text-right">
              {formatBound(
                selection.endEpochSeconds,
                selection.endEpochSeconds - selection.startEpochSeconds,
              )}
            </span>
          </div>
        </>
      ) : null}
    </div>
  );
}

/** Compatibility name for existing geographic call sites. */
export const GeoTemporalController = WorldTimeController;

function TemporalIconButton({
  label,
  pressed,
  disabled,
  onClick,
  children,
}: {
  label: LocalizedText;
  pressed?: boolean;
  disabled?: boolean;
  onClick: () => void;
  children: ReactNode;
}) {
  const { t: i18nT } = useI18n();
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <button
          type="button"
          aria-label={i18nT(label)}
          aria-pressed={pressed}
          disabled={disabled}
          onClick={onClick}
          className={cn(
            "grid size-7 shrink-0 place-items-center rounded border transition-colors focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring",
            pressed
              ? "selection-glass font-medium text-foreground"
              : "border-border text-muted-foreground hover:bg-surface-hover hover:text-foreground",
          )}
        >
          {children}
        </button>
      </TooltipTrigger>
      <TooltipContent side="top">{i18nT(label)}</TooltipContent>
    </Tooltip>
  );
}
