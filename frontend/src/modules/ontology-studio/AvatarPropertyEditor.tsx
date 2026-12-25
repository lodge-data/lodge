import { useI18n } from "@/lib/i18n";
import type { OntologyProperty } from "./schemaApi";
import { avatarPropertyIsValid } from "./schemaEntityDraft";

export function AvatarPropertyEditor({
  properties,
  value,
  onChange,
}: {
  properties: OntologyProperty[];
  value: string;
  onChange: (value: string) => void;
}) {
  const { t: i18nT } = useI18n();
  const choices = properties.filter(
    (property) => property.name.trim() && (property.type === "url" || property.type === "string"),
  );
  const missing = !avatarPropertyIsValid(value, properties);
  return (
    <label className="block space-y-1 text-sm">
      <span>{i18nT("Picture URL detail")}</span>
      <select
        className="h-8 w-full border border-border bg-background px-2 text-sm"
        value={value}
        onChange={(event) => onChange(event.target.value)}
      >
        <option value="">{i18nT("None")}</option>
        {missing && <option value={value}>{value}</option>}
        {choices.map((property) => (
          <option key={property.name} value={property.name.trim()}>{property.name}</option>
        ))}
      </select>
    </label>
  );
}
