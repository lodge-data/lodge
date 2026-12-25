import { getActiveLocale } from "@/lib/i18n";
/**
 * Choose the time unit a timeline should be measured in from the data itself.
 *
 * A slider is only useful when its step is the size of a real change in the
 * data. Fixing that step at one year made a thirty-second camera capture
 * unreadable: every tick read "2026", the handle could not move because the
 * first and last observation fell in the same year, and the as-of probe landed
 * months away from the only instant that had values.
 *
 * So the unit is derived, not declared. Given the observed span, this picks the
 * finest unit that still yields a slider a person can drag, and everything
 * downstream (labels, step size, and the granularity sent to the timeseries
 * API) follows from that one decision.
 */

export type TimeUnit = "second" | "minute" | "hour" | "day" | "month" | "year";

/** Seconds per unit. Month and year are averages; they position ticks and
 * size steps, and are never used to name a calendar date. */
const UNIT_SECONDS: Record<TimeUnit, number> = {
  second: 1,
  minute: 60,
  hour: 3_600,
  day: 86_400,
  month: 2_629_746,
  year: 31_556_952,
};

/** Finest first: the search takes the first unit that fits. */
const UNITS: readonly TimeUnit[] = [
  "second",
  "minute",
  "hour",
  "day",
  "month",
  "year",
];

/**
 * Most steps a slider may span. Past roughly this many, one step stops being a
 * distinguishable drag position and the control becomes a continuous smear, so
 * the next coarser unit is the more honest scale.
 */
export const MAX_TIMELINE_STEPS = 500;

/** The granularity each unit asks the timeseries API for. */
const UNIT_GRANULARITY: Record<TimeUnit, string> = {
  second: "raw",
  minute: "minute",
  hour: "hour",
  day: "day",
  month: "month",
  year: "year",
};

export interface TimelineScale {
  unit: TimeUnit;
  /** Slider step, in seconds. */
  stepSeconds: number;
  /** Granularity for `/timeseries/{property}` at this scale. */
  granularity: string;
  startEpochSeconds: number;
  endEpochSeconds: number;
}

export function unitSeconds(unit: TimeUnit): number {
  return UNIT_SECONDS[unit];
}

/**
 * The finest unit whose step count fits in a draggable slider.
 *
 * Falls back to "year" for spans so long that even year-steps overflow, since
 * there is no coarser unit to escalate to.
 */
export function chooseTimeUnit(spanSeconds: number): TimeUnit {
  const span = Number.isFinite(spanSeconds) ? Math.max(spanSeconds, 0) : 0;
  for (const unit of UNITS) {
    if (span / UNIT_SECONDS[unit] <= MAX_TIMELINE_STEPS) return unit;
  }
  return "year";
}

/**
 * Fit a scale to the interval the data actually occupies.
 *
 * A degenerate interval (one observation, or several inside the same instant)
 * is padded to a single step so the handle has somewhere to sit and the range
 * labels differ. Without that the slider disables itself and the operator
 * cannot tell a working timeline from a broken one.
 */
export function timelineScale(
  firstEpochSeconds: number,
  lastEpochSeconds: number,
): TimelineScale {
  const first = Math.min(firstEpochSeconds, lastEpochSeconds);
  const last = Math.max(firstEpochSeconds, lastEpochSeconds);
  const unit = chooseTimeUnit(last - first);
  const stepSeconds = UNIT_SECONDS[unit];
  if (last - first < stepSeconds) {
    // Anchor the pad on the observation so the value stays reachable.
    return {
      unit,
      stepSeconds,
      granularity: UNIT_GRANULARITY[unit],
      startEpochSeconds: first,
      endEpochSeconds: first + stepSeconds,
    };
  }
  return {
    unit,
    stepSeconds,
    granularity: UNIT_GRANULARITY[unit],
    startEpochSeconds: first,
    endEpochSeconds: last,
  };
}

/**
 * Name an instant at the given unit.
 *
 * Sub-day units render in the viewer's local time, because an observation
 * happened at a wall-clock moment a person remembers. Day and coarser render in
 * UTC, preserving the existing behaviour that keeps a naive midnight timestamp
 * from sliding into the previous day west of Greenwich.
 */
export function formatAtUnit(epochSeconds: number, unit: TimeUnit): string {
  const date = new Date(epochSeconds * 1_000);
  if (Number.isNaN(date.getTime())) return "";
  switch (unit) {
    // Sub-day labels carry the year too: a scale collapses to these units
    // whenever its whole span is short, and a span probing a single season
    // rendered "Jun 30, 7:00 PM" with no way to tell which year it meant.
    case "second":
      return date.toLocaleString(getActiveLocale(), {
        year: "numeric",
        month: "short",
        day: "numeric",
        hour: "numeric",
        minute: "2-digit",
        second: "2-digit",
      });
    case "minute":
      return date.toLocaleString(getActiveLocale(), {
        year: "numeric",
        month: "short",
        day: "numeric",
        hour: "numeric",
        minute: "2-digit",
      });
    case "hour":
      return date.toLocaleString(getActiveLocale(), {
        year: "numeric",
        month: "short",
        day: "numeric",
        hour: "numeric",
      });
    case "day":
      return date.toLocaleDateString(getActiveLocale(), {
        timeZone: "UTC",
        year: "numeric",
        month: "short",
        day: "numeric",
      });
    case "month":
      return date.toLocaleDateString(getActiveLocale(), {
        timeZone: "UTC",
        year: "numeric",
        month: "short",
      });
    case "year":
      return String(date.getUTCFullYear());
  }
}

/** Compact form for the tick marks under the slider.
 *
 * Ticks deliberately omit the year even at sub-day units: three of them share
 * one 9px flex row, and the effective-value label above the slider carries
 * the full year-bearing form from formatAtUnit. */
export function formatTickAtUnit(epochSeconds: number, unit: TimeUnit): string {
  const date = new Date(epochSeconds * 1_000);
  if (Number.isNaN(date.getTime())) return "";
  switch (unit) {
    case "second":
    case "minute":
      return date.toLocaleTimeString(getActiveLocale(), {
        hour: "numeric",
        minute: "2-digit",
        ...(unit === "second" ? { second: "2-digit" } : {}),
      });
    case "hour":
      return date.toLocaleString(getActiveLocale(), {
        month: "short",
        day: "numeric",
        hour: "numeric",
      });
    default:
      return formatAtUnit(epochSeconds, unit);
  }
}

const HAS_ZONE = /(?:Z|[+-]\d{2}:?\d{2})$/i;

/**
 * Epoch seconds for an ISO timestamp, or null when it is unparseable.
 *
 * The timeseries API serialises UTC instants with no offset
 * ("2026-08-19T22:34:42.764000"). `Date.parse` reads a bare date-time as LOCAL
 * time, so every observation slid by the viewer's UTC offset: five hours in
 * Chicago, which pushed the end of a half-hour timeline into the evening and
 * left the handle resting past the data. A zone-qualified string is left
 * exactly as sent.
 */
export function epochSecondsOf(iso: string | null | undefined): number | null {
  if (!iso) return null;
  const normalised = iso.includes("T") && !HAS_ZONE.test(iso) ? `${iso}Z` : iso;
  const parsed = Date.parse(normalised);
  return Number.isNaN(parsed) ? null : Math.floor(parsed / 1_000);
}

/**
 * How to describe an observation relative to where the handle sits.
 *
 * "This year" is meaningless when the whole timeline is thirty seconds wide, so
 * the phrasing follows the scale: within one step reads as current, otherwise
 * it names the instant the value came from.
 */
export function observedLabelAtUnit(
  observedEpochSeconds: number,
  selectedEpochSeconds: number,
  unit: TimeUnit,
): string {
  const distance = Math.abs(observedEpochSeconds - selectedEpochSeconds);
  if (distance < UNIT_SECONDS[unit]) return "Current";
  return formatAtUnit(observedEpochSeconds, unit);
}

/** Axis steps a reader expects, finest first, as multiples of each unit. */
const TICK_MULTIPLES: Record<TimeUnit, number[]> = {
  second: [1, 5, 15, 30],
  minute: [1, 5, 15, 30],
  hour: [1, 3, 6, 12],
  day: [1, 2, 7, 14],
  month: [1, 3, 6],
  year: [1, 2, 5, 10, 25, 50, 100],
};
const TICK_STEPS = UNITS.flatMap((unit) =>
  TICK_MULTIPLES[unit].map((count) => ({ unit, count })),
);

/**
 * Tick instants on round calendar boundaries: every 5 years, every quarter,
 * every day. Evenly divided instants landed on dates like "Nov 2011" and
 * "Aug 2015", which a reader cannot count across. Each tick is labelled at
 * its step's own unit, so a year step reads "2019" and an hour step reads
 * the hour. Year, month and day steps align in UTC, as their labels do.
 */
export function calendarTicks(
  window: { startEpochSeconds: number; endEpochSeconds: number },
  maxTicks: number,
): { epochs: number[]; unit: TimeUnit } {
  const start = window.startEpochSeconds;
  const end = window.endEpochSeconds;
  const span = end - start;
  const limit = Math.max(2, Math.floor(maxTicks));
  if (!Number.isFinite(span) || span <= 0) {
    return { epochs: Number.isFinite(start) ? [start] : [], unit: "year" };
  }
  // Past the coarsest listed step, grow the year step so the count stays at
  // the limit however long the span is.
  const step = TICK_STEPS.find(
    ({ unit, count }) => span / (UNIT_SECONDS[unit] * count) <= limit,
  ) ?? {
    unit: "year" as const,
    count: Math.ceil(span / UNIT_SECONDS.year / limit),
  };
  const epochs: number[] = [];
  if (step.unit === "year" || step.unit === "month") {
    const stepMonths = step.unit === "year" ? step.count * 12 : step.count;
    const first = new Date(start * 1_000);
    let monthIndex =
      Math.ceil(
        (first.getUTCFullYear() * 12 + first.getUTCMonth()) / stepMonths,
      ) * stepMonths;
    for (;;) {
      const epoch =
        Date.UTC(Math.floor(monthIndex / 12), monthIndex % 12, 1) / 1_000;
      if (epoch > end || epochs.length > limit * 2) break;
      if (epoch >= start) epochs.push(epoch);
      monthIndex += stepMonths;
    }
  } else {
    const stepSeconds = UNIT_SECONDS[step.unit] * step.count;
    for (
      let epoch = Math.ceil(start / stepSeconds) * stepSeconds;
      epoch <= end && epochs.length <= limit * 2;
      epoch += stepSeconds
    ) {
      epochs.push(epoch);
    }
  }
  return { epochs, unit: step.unit };
}
