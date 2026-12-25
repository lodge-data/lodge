export interface OntologyProperty {
  name: string;
  type: string;
  required?: boolean;
  description?: string | null;
  enum_values?: string[] | null;
}

export function normalizeProperties(
  properties: Record<string, unknown>[] | OntologyProperty[] | null | undefined,
): OntologyProperty[] {
  if (!Array.isArray(properties)) return [];
  return properties.map((property) => ({
    name: typeof property.name === "string" ? property.name : "",
    type: typeof property.type === "string" ? property.type : "string",
    required:
      typeof property.required === "boolean" ? property.required : false,
    description:
      typeof property.description === "string" ? property.description : "",
    enum_values: Array.isArray(property.enum_values)
      ? property.enum_values.filter((value): value is string => {
          return typeof value === "string";
        })
      : null,
  }));
}

export function cleanProperties(properties: OntologyProperty[]) {
  return properties
    .map((property) => {
      const cleaned: OntologyProperty = {
        name: property.name.trim(),
        type: property.type,
        required: property.required === true,
      };
      const description = property.description?.trim();
      if (description) cleaned.description = description;
      if (property.type === "enum") {
        const values =
          property.enum_values
            ?.map((value) => value.trim())
            .filter((value) => value.length > 0) ?? [];
        cleaned.enum_values = Array.from(new Set(values));
      }
      return cleaned;
    })
    .filter((property) => property.name.length > 0);
}
