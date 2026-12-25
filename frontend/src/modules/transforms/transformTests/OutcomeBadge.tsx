import { IconCheck, IconX } from "@tabler/icons-react";
import type { TransformTestSummary } from "../api";
import { useI18n } from "@/lib/i18n";

export function OutcomeBadge({
  outcome,
}: {
  outcome: TransformTestSummary["last_outcome"];
}) {
  const { t: i18nT } = useI18n();
  if (outcome === "pass") {
    return (
      <span className="inline-flex items-center gap-1 rounded bg-emerald-500/15 px-1.5 py-0.5 text-caption font-medium text-emerald-700 dark:text-emerald-400">
        <IconCheck size={11} aria-hidden />
        {i18nT("pass")}
      </span>
    );
  }
  if (outcome === "fail") {
    return (
      <span className="inline-flex items-center gap-1 rounded bg-destructive/15 px-1.5 py-0.5 text-caption font-medium text-destructive">
        <IconX size={11} aria-hidden />
        {i18nT("fail")}
      </span>
    );
  }
  if (outcome === "error") {
    return (
      <span className="inline-flex items-center gap-1 rounded bg-amber-500/15 px-1.5 py-0.5 text-caption font-medium text-amber-700 dark:text-amber-400">
        {i18nT("error")}
      </span>
    );
  }
  return (
    <span className="rounded bg-muted px-1.5 py-0.5 text-caption text-muted-foreground">
      {i18nT("never run")}
    </span>
  );
}
