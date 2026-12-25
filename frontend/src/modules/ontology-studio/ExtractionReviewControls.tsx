import { useEffect, useState } from "react";
import { toast } from "sonner";

import { defineText, useI18n, type LocalizedText } from "@/lib/i18n";

import {
  fetchExtractionReviewMode,
  saveExtractionReviewMode,
  type ExtractionReviewMode,
} from "./extractionReviewApi";

const MODE_OPTIONS: ReadonlyArray<{
  value: ExtractionReviewMode;
  label: LocalizedText;
}> = [
  { value: "off", label: defineText("Write extraction directly") },
  { value: "hold", label: defineText("Hold extraction for review") },
];

export function CompactSelect<V extends string>({
  value,
  options,
  ariaLabel,
  disabled,
  onChange,
}: {
  value: V;
  options: ReadonlyArray<{ value: V; label: LocalizedText }>;
  ariaLabel: string;
  disabled?: boolean;
  onChange: (value: V) => void;
}) {
  const { t: i18nT } = useI18n();
  return (
    <select
      aria-label={ariaLabel}
      value={value}
      disabled={disabled}
      onChange={(event) => onChange(event.target.value as V)}
      className="h-7 rounded border border-border bg-background px-2 text-xs"
    >
      {options.map((option) => (
        <option key={option.value} value={option.value}>
          {i18nT(option.label)}
        </option>
      ))}
    </select>
  );
}

/** The project's switch between writing extraction directly and holding it. */
export function ExtractionReviewModeSelect({
  projectId,
  onMode,
}: {
  projectId: string;
  onMode: (mode: ExtractionReviewMode) => void;
}) {
  const { t: i18nT } = useI18n();
  const [mode, setMode] = useState<ExtractionReviewMode | null>(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    fetchExtractionReviewMode(projectId, controller.signal)
      .then((settings) => {
        setMode(settings.mode);
        onMode(settings.mode);
      })
      .catch((cause) => {
        if (controller.signal.aborted) return;
        toast.error(
          cause instanceof Error
            ? cause.message
            : i18nT("Failed to load the setting"),
        );
      });
    return () => controller.abort();
  }, [i18nT, onMode, projectId]);

  const change = async (next: ExtractionReviewMode) => {
    setSaving(true);
    try {
      const saved = await saveExtractionReviewMode(projectId, next);
      setMode(saved.mode);
      onMode(saved.mode);
      toast.success(
        saved.mode === "hold"
          ? i18nT("New extractions are held for review")
          : i18nT("New extractions are written directly"),
      );
    } catch (cause) {
      toast.error(
        cause instanceof Error
          ? cause.message
          : i18nT("Failed to save the setting"),
      );
    } finally {
      setSaving(false);
    }
  };

  if (mode === null) {
    return (
      <div className="h-7 w-44 animate-pulse rounded bg-muted/60" aria-hidden />
    );
  }
  return (
    <CompactSelect
      ariaLabel={i18nT("Extraction review mode")}
      value={mode}
      options={MODE_OPTIONS}
      disabled={saving}
      onChange={(value) => void change(value)}
    />
  );
}
