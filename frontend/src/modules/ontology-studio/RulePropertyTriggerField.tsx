export function PropertyTriggerField({
  properties,
  value,
  onChange,
}: {
  properties: Array<{ value: string; label: string }>;
  value: string;
  onChange: (value: string) => void;
}) {
  const available = properties.some((property) => property.value === value)
    ? properties
    : value
      ? [...properties, { value, label: `${value} (not in current schema)` }]
      : properties;
  return (
    <label className="block text-xs font-medium">
      Property
      <select
        aria-label="Property that triggers the automation"
        className="mt-1 h-9 w-full border border-border bg-background px-2 text-sm"
        value={value}
        onChange={(event) => onChange(event.target.value)}
        disabled={available.length === 0}
      >
        <option value="">
          {available.length > 0
            ? "Choose a property"
            : "No properties declared"}
        </option>
        {available.map((property) => (
          <option key={property.value} value={property.value}>
            {property.label}
          </option>
        ))}
      </select>
    </label>
  );
}
