import type { CronMode } from "./types";
import { defineText, getActiveLocale } from "@/lib/i18n";

export const WEEKDAYS = [
  ["0", defineText("Sunday")],
  ["1", defineText("Monday")],
  ["2", defineText("Tuesday")],
  ["3", defineText("Wednesday")],
  ["4", defineText("Thursday")],
  ["5", defineText("Friday")],
  ["6", defineText("Saturday")],
] as const;

const UUID_RE =
  /[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}/i;

export function formatDate(iso: string): string {
  try {
    return new Date(iso).toLocaleString(getActiveLocale());
  } catch {
    return iso;
  }
}

export function parseCron(cron: string): {
  mode: CronMode;
  hour: string;
  minute: string;
  weekday: string;
  monthday: string;
  custom: string;
} {
  const parts = cron.trim().split(/\s+/);
  if (parts.length !== 5) {
    return {
      mode: "custom",
      hour: "3",
      minute: "0",
      weekday: "1",
      monthday: "1",
      custom: cron,
    };
  }
  const [minute, hour, dayOfMonth, month, dayOfWeek] = parts;
  const plainTime = /^\d+$/.test(minute) && /^\d+$/.test(hour);
  if (!plainTime) {
    return {
      mode: "custom",
      hour: "3",
      minute: "0",
      weekday: "1",
      monthday: "1",
      custom: cron,
    };
  }
  if (month === "*" && dayOfMonth === "*" && dayOfWeek === "*") {
    return {
      mode: "daily",
      hour,
      minute,
      weekday: "1",
      monthday: "1",
      custom: cron,
    };
  }
  if (month === "*" && dayOfMonth === "*" && /^\d+$/.test(dayOfWeek)) {
    return {
      mode: "weekly",
      hour,
      minute,
      weekday: dayOfWeek,
      monthday: "1",
      custom: cron,
    };
  }
  if (month === "*" && /^\d+$/.test(dayOfMonth) && dayOfWeek === "*") {
    return {
      mode: "monthly",
      hour,
      minute,
      weekday: "1",
      monthday: dayOfMonth,
      custom: cron,
    };
  }
  return {
    mode: "custom",
    hour,
    minute,
    weekday: "1",
    monthday: "1",
    custom: cron,
  };
}

export function buildCron(
  mode: CronMode,
  hour: string,
  minute: string,
  weekday: string,
  monthday: string,
  custom: string,
): string {
  if (mode === "daily") return `${minute} ${hour} * * *`;
  if (mode === "weekly") return `${minute} ${hour} * * ${weekday}`;
  if (mode === "monthly") return `${minute} ${hour} ${monthday} * *`;
  return custom.trim();
}

export function extractUuid(value: string): string {
  return value.match(UUID_RE)?.[0] ?? "";
}

export function formatElapsed(seconds: number): string {
  if (seconds < 60) return `${seconds}s`;
  const minutes = Math.floor(seconds / 60);
  const remainingSeconds = seconds % 60;
  return `${minutes}m ${remainingSeconds.toString().padStart(2, "0")}s`;
}
