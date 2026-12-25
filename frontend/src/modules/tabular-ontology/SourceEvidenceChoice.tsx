import { useI18n } from "@/lib/i18n";

export type SourceEvidenceChoiceValue = "" | "row" | "property";

export function SourceEvidenceChoice({
  value,
  disabled,
  onChange,
}: {
  value: unknown;
  disabled: boolean;
  onChange: (value: SourceEvidenceChoiceValue) => void;
}) {
  const { t } = useI18n();
  const selection =
    value == null
      ? ""
      : value === "row" || value === "property"
        ? value
        : "other";

  return (
    <label className="block space-y-1 text-xs">
      <span className="font-medium text-muted-foreground">
        {t("Source evidence")}
      </span>
      <select
        value={selection}
        onChange={(event) =>
          onChange(event.target.value as SourceEvidenceChoiceValue)
        }
        disabled={disabled}
        className="h-8 w-full rounded border border-border bg-background px-2 text-xs"
      >
        <option value="">{t("Automatic")}</option>
        <option value="row">{t("Use source rows")}</option>
        <option value="property">{t("Record each property")}</option>
        {selection === "other" && (
          <option value="other" disabled>
            {t("Other saved setting")}
          </option>
        )}
      </select>
      <span className="block text-muted-foreground">
        {t(
          "Both options keep source-row evidence. Using source rows stores fewer records and finds property sources when needed. Recording each property stores separate evidence and may take more time and space. Automatic uses the mapping's default.",
        )}
      </span>
    </label>
  );
}
