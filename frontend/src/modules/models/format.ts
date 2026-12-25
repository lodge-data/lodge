import { getActiveLocale } from "@/lib/i18n";

/** Dollars a person typed, as the micro-USD integers the API stores. */
export function usdToMicroUsd(usd: number): number {
  return Math.round(usd * 1_000_000);
}

export function microUsdToUsd(microUsd: number): number {
  return microUsd / 1_000_000;
}

export function formatMicroUsd(value: number | null, currency = "USD"): string {
  if (value === null) return "Pending";
  return new Intl.NumberFormat(getActiveLocale(), {
    style: "currency",
    currency,
    minimumFractionDigits: value < 10_000_000 ? 2 : 0,
    maximumFractionDigits: value < 10_000_000 ? 4 : 0,
  }).format(value / 1_000_000);
}

export function formatDuration(seconds: number): string {
  if (seconds < 3600) return `${Math.ceil(seconds / 60)} min`;
  const hours = seconds / 3600;
  return `${Number.isInteger(hours) ? hours : hours.toFixed(1)} hr`;
}

export function progressPercent(
  progress: Record<string, unknown>,
): number | null {
  const candidates = [progress.percent, progress.percentage, progress.progress];
  const value = candidates.find((item) => typeof item === "number");
  if (typeof value !== "number" || !Number.isFinite(value)) return null;
  return Math.max(0, Math.min(100, value <= 1 ? value * 100 : value));
}
