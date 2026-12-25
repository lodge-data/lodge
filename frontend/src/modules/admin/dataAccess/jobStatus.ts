import { defineSourceText as i18nT } from "@/lib/i18n";

// Shared status vocabulary for access work (jobs, reviews, approvals).

type Tone = "neutral" | "accent" | "warn" | "danger" | "good";

const IN_FLIGHT = new Set(["queued", "running", "stalled", "cancelling"]);

/** Whether work in this status may still change, so its view keeps polling. */
export const isInFlight = (status: string | null | undefined): boolean =>
  !!status && IN_FLIGHT.has(status);

export const statusLabel = (
  status: string,
  overrides: Partial<Record<string, string>> = {},
): string =>
  overrides[status] ??
  {
    queued: i18nT("Queued"),
    running: i18nT("Running"),
    stalled: i18nT("Stalled"),
    cancelling: i18nT("Cancelling"),
    succeeded: i18nT("Done"),
    failed: i18nT("Failed"),
    cancelled: i18nT("Cancelled"),
  }[status] ??
  status;

export const statusTone = (status: string): Tone =>
  (
    ({
      queued: "neutral",
      running: "accent",
      stalled: "warn",
      cancelling: "warn",
      succeeded: "good",
      failed: "danger",
      cancelled: "warn",
    }) as Record<string, Tone>
  )[status] ?? "neutral";

export const formatWhen = (value: string | null | undefined): string =>
  value ? new Date(value).toLocaleString() : "";
