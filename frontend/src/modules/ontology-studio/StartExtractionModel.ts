import type { ExtractionScopeKind } from "@/modules/admin/ontologyCompleteness/extractionBatchApi";
import { defineText, type LocalizedText } from "@/lib/i18n";

export const EXTRACTION_SCOPE_OPTIONS: Array<{
  value: ExtractionScopeKind;
  label: LocalizedText;
  hint: LocalizedText;
}> = [
  {
    value: "all",
    label: defineText("All documents"),
    hint: defineText("Re-extract every document"),
  },
  {
    value: "stale",
    label: defineText("Only stale"),
    hint: defineText("Changed since their last run"),
  },
  {
    value: "never_run",
    label: defineText("Only never-run"),
    hint: defineText("No successful extraction yet"),
  },
  {
    value: "selected",
    label: defineText("Selected"),
    hint: defineText("Documents checked in the Assets tab"),
  },
];

export function extractionScopeOption(scope: ExtractionScopeKind) {
  return EXTRACTION_SCOPE_OPTIONS.find((option) => option.value === scope);
}
