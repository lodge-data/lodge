import type { MultiSelectOption } from "@/components/ui/multi-select-popover";
import type { EntityType } from "@/modules/admin/entityTypes/types";

export function schemaOptions(
  declared: string[],
  selected: string[],
): MultiSelectOption[] {
  const declaredSet = new Set(declared);
  return [...new Set([...declared, ...selected])]
    .filter(Boolean)
    .sort((left, right) => left.localeCompare(right))
    .map((value) => ({
      value,
      label: declaredSet.has(value)
        ? value
        : `${value} (not in current schema)`,
    }));
}

export function entityPropertyOptions(
  entityType: EntityType | null,
): Array<{ value: string; label: string }> {
  return (entityType?.properties ?? []).flatMap((property) => {
    const name = typeof property.name === "string" ? property.name.trim() : "";
    if (!name) return [];
    const displayName =
      typeof property.display_name === "string"
        ? property.display_name.trim()
        : "";
    return [{ value: name, label: displayName || name }];
  });
}
