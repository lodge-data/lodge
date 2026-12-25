export type PillTone = "neutral" | "accent" | "warn" | "danger" | "good";

/** Tinted fill and text per tone, shared with notices that use the same colours. */
export const PILL_TONES: Record<PillTone, string> = {
  neutral: "bg-muted text-muted-foreground",
  accent: "bg-surface-active text-primary",
  warn: "bg-amber-500/12 text-amber-700 dark:text-amber-400",
  danger: "bg-destructive/10 text-destructive",
  good: "bg-emerald-500/12 text-emerald-700 dark:text-emerald-400",
};
