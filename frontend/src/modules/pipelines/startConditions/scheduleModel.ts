// Operator-friendly schedule model. The backend stores a 5-field cron string;
// operators think in "every Monday at 9am". This module is the single place
// that converts between the two so the canvas and the start-condition modal agree.

import { getUserTimeZone } from "@/lib/i18n/format";
import {
  defineText,
  interpolateMessage,
  sourceText,
  type I18nContextValue,
} from "@/lib/i18n";
import type { LocalizedText } from "@/lib/i18n";

export type ScheduleFrequency = "daily" | "weekdays" | "weekly" | "monthly";

export interface FriendlySchedule {
  frequency: ScheduleFrequency;
  weekday: number; // 0 (Sun) – 6 (Sat), used when frequency === "weekly"
  monthday: number; // 1 – 31, used when frequency === "monthly"
  hour: number; // 0 – 23
  minute: number; // 0 – 59
}

export const WEEKDAYS: Array<{
  value: number;
  label: LocalizedText;
  short: LocalizedText;
}> = [
  { value: 1, label: defineText("Monday"), short: defineText("Mon") },
  { value: 2, label: defineText("Tuesday"), short: defineText("Tue") },
  { value: 3, label: defineText("Wednesday"), short: defineText("Wed") },
  { value: 4, label: defineText("Thursday"), short: defineText("Thu") },
  { value: 5, label: defineText("Friday"), short: defineText("Fri") },
  { value: 6, label: defineText("Saturday"), short: defineText("Sat") },
  { value: 0, label: defineText("Sunday"), short: defineText("Sun") },
];

export const DEFAULT_SCHEDULE: FriendlySchedule = {
  frequency: "weekly",
  weekday: 1,
  monthday: 1,
  hour: 9,
  minute: 0,
};

// Curated IANA timezones for the schedule picker. IANA identifiers (never
// abbreviations like "CST", which are ambiguous and aren't valid zones): the
// backend evaluates the cron in exactly this string via zoneinfo. US zones
// first since that's the common case; the operator's own detected zone and any
// value already stored are folded in by `timezoneOptions` so the select always
// shows the current selection.
export const TIMEZONE_OPTIONS: Array<{ value: string; label: LocalizedText }> =
  [
    { value: "UTC", label: defineText("UTC") },
    {
      value: "America/New_York",
      label: defineText("Eastern (New York)"),
    },
    { value: "America/Chicago", label: defineText("Central (Chicago)") },
    { value: "America/Denver", label: defineText("Mountain (Denver)") },
    {
      value: "America/Phoenix",
      label: defineText("Mountain, no DST (Phoenix)"),
    },
    {
      value: "America/Los_Angeles",
      label: defineText("Pacific (Los Angeles)"),
    },
    {
      value: "America/Anchorage",
      label: defineText("Alaska (Anchorage)"),
    },
    { value: "Pacific/Honolulu", label: defineText("Hawaii (Honolulu)") },
    { value: "America/Sao_Paulo", label: defineText("São Paulo") },
    { value: "Europe/London", label: defineText("London") },
    {
      value: "Europe/Paris",
      label: defineText("Central Europe (Paris)"),
    },
    {
      value: "Europe/Athens",
      label: defineText("Eastern Europe (Athens)"),
    },
    { value: "Asia/Kolkata", label: defineText("India (Kolkata)") },
    { value: "Asia/Singapore", label: defineText("Singapore") },
    { value: "Asia/Tokyo", label: defineText("Tokyo") },
    { value: "Australia/Sydney", label: defineText("Sydney") },
  ];

/** The operator's own IANA zone, or "UTC" if the browser won't resolve it. */
export function detectTimezone(): string {
  try {
    return getUserTimeZone() || "UTC";
  } catch {
    return "UTC";
  }
}

// Legacy freeform values from when Timezone was a text field. US abbreviations
// map unambiguously to an IANA zone (standard and daylight both point at the
// same zone; the zone itself carries the DST rule). Anything not here is left
// as-is for `timezoneOptions` to flag.
const LEGACY_TZ_ALIASES: Record<string, string> = {
  ET: "America/New_York",
  EST: "America/New_York",
  EDT: "America/New_York",
  CT: "America/Chicago",
  CST: "America/Chicago",
  CDT: "America/Chicago",
  MT: "America/Denver",
  MST: "America/Denver",
  MDT: "America/Denver",
  PT: "America/Los_Angeles",
  PST: "America/Los_Angeles",
  PDT: "America/Los_Angeles",
  AKST: "America/Anchorage",
  AKDT: "America/Anchorage",
  HST: "Pacific/Honolulu",
  GMT: "UTC",
  Z: "UTC",
};

/**
 * Resolve a stored timezone to a valid IANA zone for the picker: a real zone
 * passes through, a known legacy abbreviation (e.g. "CST") maps to its zone
 * so an old trigger self-heals instead of dead-ending at save-time
 * validation, and anything else is returned unchanged for the picker to flag.
 */
export function normalizeStoredTimezone(stored: string): string {
  const value = stored.trim();
  if (!value) return "UTC";
  // Alias FIRST, before the Intl check: browser/Node `Intl` accepts several
  // legacy abbreviations ("CST", "EST", ...) that the backend's zoneinfo
  // rejects, so trusting Intl here would pass "CST" straight to a save that
  // fails validation. The map is the authority for those.
  const alias = LEGACY_TZ_ALIASES[value.toUpperCase()];
  if (alias) return alias;
  // A real IANA zone passes through; an unknown value is returned as-is for
  // `timezoneOptions` to append and flag.
  return value;
}

/**
 * The picker's options with `current` guaranteed present: a stored value the
 * curated list doesn't cover (a rarer zone, or a legacy freeform "CST") is
 * appended so the select renders it instead of silently snapping to another
 * zone. Marked so the UI can flag a legacy value as needing re-selection.
 */
export function timezoneOptions(
  current: string,
): Array<{ value: string; label: LocalizedText; legacy?: boolean }> {
  const options: Array<{
    value: string;
    label: LocalizedText;
    legacy?: boolean;
  }> = [...TIMEZONE_OPTIONS];
  if (current && !options.some((option) => option.value === current)) {
    const legacy = !isValidTimezone(current);
    options.push({
      value: current,
      label: legacy
        ? defineText("{value0} (not a valid timezone)", {
            value0: current,
          })
        : current,
      legacy,
    });
  }
  return options;
}

function isValidTimezone(name: string): boolean {
  try {
    // Intl throws RangeError on an unknown/abbreviation zone like "CST".
    Intl.DateTimeFormat(undefined, { timeZone: name });
    return true;
  } catch {
    return false;
  }
}

export function buildCron(schedule: FriendlySchedule): string {
  const { minute, hour } = schedule;
  switch (schedule.frequency) {
    case "daily":
      return `${minute} ${hour} * * *`;
    case "weekdays":
      return `${minute} ${hour} * * 1-5`;
    case "weekly":
      return `${minute} ${hour} * * ${schedule.weekday}`;
    case "monthly":
      return `${minute} ${hour} ${schedule.monthday} * *`;
  }
}

/** Parse a cron string into the friendly model, or null if it is custom. */
export function parseCron(expression: string): FriendlySchedule | null {
  const parts = expression.trim().split(/\s+/);
  if (parts.length !== 5) return null;
  const [minuteRaw, hourRaw, dom, month, dow] = parts;
  if (!/^\d{1,2}$/.test(minuteRaw) || !/^\d{1,2}$/.test(hourRaw)) return null;
  const minute = Number(minuteRaw);
  const hour = Number(hourRaw);
  if (minute > 59 || hour > 23) return null;
  if (month !== "*") return null;

  const base = { ...DEFAULT_SCHEDULE, hour, minute };
  if (dom === "*" && dow === "*") return { ...base, frequency: "daily" };
  if (dom === "*" && dow === "1-5") return { ...base, frequency: "weekdays" };
  if (dom === "*" && /^[0-6]$/.test(dow)) {
    return { ...base, frequency: "weekly", weekday: Number(dow) };
  }
  if (
    /^\d{1,2}$/.test(dom) &&
    dow === "*" &&
    Number(dom) >= 1 &&
    Number(dom) <= 31
  ) {
    return { ...base, frequency: "monthly", monthday: Number(dom) };
  }
  return null;
}

export function describeSchedule(
  expression: string,
  translate: I18nContextValue["t"] = (message, values) =>
    interpolateMessage(sourceText(message), values),
): string {
  const parsed = parseCron(expression);
  if (!parsed) return translate(defineText("Custom schedule"));
  const time = formatTime(parsed.hour, parsed.minute);
  switch (parsed.frequency) {
    case "daily":
      return translate(defineText("Every day at {time}"), { time });
    case "weekdays":
      return translate(defineText("Every weekday at {time}"), { time });
    case "weekly": {
      const day =
        WEEKDAYS.find((entry) => entry.value === parsed.weekday)?.label ??
        "day";
      return translate(defineText("Every {day} at {time}"), {
        day: translate(day),
        time,
      });
    }
    case "monthly":
      return translate(
        defineText("On day {day} of each month at {time}"),
        {
          day: parsed.monthday,
          time,
        },
      );
  }
}

export function formatTime(hour: number, minute: number): string {
  const period = hour < 12 ? "AM" : "PM";
  const display = hour % 12 === 0 ? 12 : hour % 12;
  return `${display}:${String(minute).padStart(2, "0")} ${period}`;
}

/** "09:00" <-> {hour, minute} for a native time input. */
export function toTimeInput(hour: number, minute: number): string {
  return `${String(hour).padStart(2, "0")}:${String(minute).padStart(2, "0")}`;
}

export function fromTimeInput(
  value: string,
): { hour: number; minute: number } | null {
  const match = /^(\d{1,2}):(\d{2})$/.exec(value.trim());
  if (!match) return null;
  const hour = Number(match[1]);
  const minute = Number(match[2]);
  if (hour > 23 || minute > 59) return null;
  return { hour, minute };
}

// Draft of the schedule picker: one shape for intervals and calendar times.

export type RepeatChoice = "interval" | ScheduleFrequency | "custom";
export type IntervalUnit = "minutes" | "hours" | "days";

export interface ScheduleDraft {
  repeat: RepeatChoice;
  intervalAmount: string;
  intervalUnit: IntervalUnit;
  schedule: FriendlySchedule;
  cronText: string;
  timezone: string;
}

const UNIT_MINUTES: Record<IntervalUnit, number> = {
  minutes: 1,
  hours: 60,
  days: 1440,
};

export const MIN_INTERVAL_MINUTES = 5;
export const MAX_INTERVAL_MINUTES = 43200;

export function intervalMinutes(draft: ScheduleDraft): number {
  const amount = Number(draft.intervalAmount);
  return Number.isInteger(amount) ? amount * UNIT_MINUTES[draft.intervalUnit] : NaN;
}

export function intervalDraft(minutes: number): {
  intervalAmount: string;
  intervalUnit: IntervalUnit;
} {
  if (minutes > 0 && minutes % 1440 === 0) {
    return { intervalAmount: String(minutes / 1440), intervalUnit: "days" };
  }
  if (minutes > 0 && minutes % 60 === 0) {
    return { intervalAmount: String(minutes / 60), intervalUnit: "hours" };
  }
  return { intervalAmount: String(minutes || 60), intervalUnit: "minutes" };
}

/** The cron string the draft stands for, or null for an interval. */
export function draftCron(draft: ScheduleDraft): string | null {
  if (draft.repeat === "interval") return null;
  if (draft.repeat === "custom") return draft.cronText.trim();
  return buildCron({ ...draft.schedule, frequency: draft.repeat });
}
