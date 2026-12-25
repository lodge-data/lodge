import { useI18n } from "@/lib/i18n";

export function TargetPropertyField({
  label,
  value,
  targetProperties,
  onChange,
}: {
  label: string;
  value: string;
  targetProperties: string[];
  onChange: (value: string) => void;
}) {
  const { t: i18nT } = useI18n();
  const available = targetProperties.includes(value)
    ? targetProperties
    : value
      ? [...targetProperties, value]
      : targetProperties;
  return (
    <label>
      <div className="mb-1 text-caption font-medium text-muted-foreground">
        {label}
      </div>
      <select
        className="h-8 w-full rounded border border-border bg-background px-2 text-sm"
        value={value}
        onChange={(event) => onChange(event.target.value)}
        disabled={available.length === 0}
      >
        <option value="">
          {available.length > 0
            ? i18nT("Choose field")
            : i18nT("No fields")}
        </option>
        {available.map((property) => (
          <option key={property} value={property}>
            {property}
            {!targetProperties.includes(property)
              ? ` (${i18nT("Missing")})`
              : ""}
          </option>
        ))}
      </select>
    </label>
  );
}
