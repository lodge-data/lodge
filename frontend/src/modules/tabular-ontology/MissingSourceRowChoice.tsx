import { useI18n } from "@/lib/i18n";

export type MissingSourceRowChoiceValue = "" | "archive" | "keep";

export function MissingSourceRowChoice({
  value,
  disabled,
  onChange,
}: {
  value: unknown;
  disabled: boolean;
  onChange: (value: MissingSourceRowChoiceValue) => void;
}) {
  const { t } = useI18n();
  const selection =
    value == null || value === ""
      ? "archive"
      : value === "archive" || value === "keep"
        ? value
        : "other";

  return (
    <label className="block space-y-1 text-xs">
      <span className="font-medium text-muted-foreground">
        {t("When a source row is removed")}
      </span>
      <select
        value={selection}
        onChange={(event) => {
          const next = event.target.value as MissingSourceRowChoiceValue;
          onChange(next === "archive" ? "" : next);
        }}
        disabled={disabled}
        className="h-8 w-full rounded border border-border bg-background px-2 text-xs"
      >
        <option value="archive">{t("Archive removed records (default)")}</option>
        <option value="keep">{t("Keep existing records")}</option>
        {selection === "other" && (
          <option value="other" disabled>
            {t("Other saved setting")}
          </option>
        )}
      </select>
      <span className="block text-muted-foreground">
        {t(
          "Archive hides records whose source row disappears unless another source still provides them. Keep leaves existing records in the ontology.",
        )}
      </span>
    </label>
  );
}
