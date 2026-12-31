import { Input } from "@/components/ui/input";
import type { EntityType } from "@/modules/admin/entityTypes/types";
import {
  bindingSource,
  bindingValue,
  recordValue,
  stringValue,
  type ActionInputDefinition,
  type BindingSource,
} from "./RuleBindingModel";

export function AutomationInputBindings({
  inputs,
  bindings,
  targetType,
  triggerKind,
  onChange,
}: {
  inputs: ActionInputDefinition[];
  bindings: Record<string, unknown>;
  targetType: EntityType | null;
  triggerKind: string;
  onChange: (name: string, source: BindingSource, value: string) => void;
}) {
  const properties = propertyOptions(targetType);

  if (!inputs.length) {
    return (
      <p className="border border-border px-3 py-2 text-xs text-muted-foreground">
        This action needs no operator inputs, so there is nothing to supply.
      </p>
    );
  }

  return (
    <div className="divide-y divide-border border border-border">
      {inputs.map((input) => (
        <BindingField
          key={input.name}
          input={input}
          value={bindings[input.name]}
          properties={properties}
          triggerKind={triggerKind}
          onChange={(source, value) => onChange(input.name, source, value)}
        />
      ))}
    </div>
  );
}

function BindingField({
  input,
  value,
  properties,
  triggerKind,
  onChange,
}: {
  input: ActionInputDefinition;
  value: unknown;
  properties: Array<{ name: string; label: string }>;
  triggerKind: string;
  onChange: (source: BindingSource, value: string) => void;
}) {
  const binding = recordValue(value);
  const source = bindingSource(binding);
  const current = bindingValue(value);

  return (
    <div className="space-y-3 px-3 py-3">
      <div>
        <div className="text-sm font-medium">
          For {input.label}
          {input.required ? <span aria-label="required"> *</span> : null}
        </div>
        <p className="mt-0.5 text-xs text-muted-foreground">
          {input.description || `Supplies the action's ${input.label} input.`}
        </p>
      </div>
      <div className="grid gap-3 sm:grid-cols-[14rem_minmax(0,1fr)]">
        <label className="text-xs font-medium">
          Use
          <select
            aria-label={`Source for ${input.label}`}
            className="mt-1 h-9 w-full border border-border bg-background px-2 text-sm"
            value={source}
            onChange={(event) =>
              onChange(event.target.value as BindingSource, "")
            }
          >
            <option value="property">A property from this object</option>
            <option value="record">This object's ID or name</option>
            <option value="event">A field from the triggering event</option>
            {source === "linked" ? (
              <option value="linked">A value from a linked object</option>
            ) : null}
            <option value="literal">The same fixed value every time</option>
          </select>
        </label>
        <BindingValueField
          input={input}
          source={source}
          value={current}
          properties={properties}
          triggerKind={triggerKind}
          onChange={(next) => onChange(source, next)}
        />
      </div>
    </div>
  );
}

function BindingValueField({
  input,
  source,
  value,
  properties,
  triggerKind,
  onChange,
}: {
  input: ActionInputDefinition;
  source: BindingSource;
  value: string;
  properties: Array<{ name: string; label: string }>;
  triggerKind: string;
  onChange: (value: string) => void;
}) {
  if (source === "property") {
    const available = properties.some((property) => property.name === value)
      ? properties
      : value
        ? [...properties, { name: value, label: `${value} (not in current schema)` }]
        : properties;
    return (
      <label className="text-xs font-medium">
        Object property
        <select
          aria-label={`Object property for ${input.label}`}
          className="mt-1 h-9 w-full border border-border bg-background px-2 text-sm"
          value={value}
          onChange={(event) => onChange(event.target.value)}
          disabled={available.length === 0}
        >
          <option value="">
            {available.length > 0 ? "Choose a property" : "No properties declared"}
          </option>
          {available.map((property) => (
            <option key={property.name} value={property.name}>
              {property.label}
            </option>
          ))}
        </select>
      </label>
    );
  }

  if (source === "linked") {
    return (
      <div className="text-xs font-medium">
        Linked object
        <p className="mt-1 flex min-h-9 items-center text-sm font-normal [overflow-wrap:anywhere]">
          {value}
        </p>
      </div>
    );
  }

  if (source === "record") {
    return (
      <label className="text-xs font-medium">
        ID or name
        <select
          aria-label={`ID or name for ${input.label}`}
          className="mt-1 h-9 w-full border border-border bg-background px-2 text-sm"
          value={value}
          onChange={(event) => onChange(event.target.value)}
        >
          <option value="">Choose ID or name</option>
          <option value="id">ID</option>
          <option value="name">Name</option>
        </select>
      </label>
    );
  }

  if (source === "literal" && input.type === "boolean") {
    return (
      <label className="text-xs font-medium">
        Fixed value
        <select
          aria-label={`Fixed value for ${input.label}`}
          className="mt-1 h-9 w-full border border-border bg-background px-2 text-sm"
          value={value}
          onChange={(event) => onChange(event.target.value)}
        >
          <option value="">Choose yes or no</option>
          <option value="true">Yes</option>
          <option value="false">No</option>
        </select>
      </label>
    );
  }

  const label = source === "event" ? "Event field name" : "Fixed value";
  return (
    <label className="text-xs font-medium">
      {label}
      <Input
        aria-label={`${label} for ${input.label}`}
        className="mt-1 h-9 text-sm"
        type={
          source === "literal" && input.type === "number" ? "number" : "text"
        }
        value={value}
        placeholder={
          source === "event"
            ? eventFieldExample(triggerKind)
            : `Enter ${input.label.toLowerCase()}`
        }
        onChange={(event) => onChange(event.target.value)}
      />
    </label>
  );
}

function propertyOptions(
  entityType: EntityType | null,
): Array<{ name: string; label: string }> {
  return (entityType?.properties ?? []).flatMap((raw) => {
    const property = recordValue(raw);
    const name = stringValue(property.name);
    if (!name) return [];
    return [
      {
        name,
        label:
          stringValue(property.display_name) ||
          stringValue(property.title) ||
          propertyLabel(name),
      },
    ];
  });
}

function eventFieldExample(triggerKind: string): string {
  if (triggerKind === "property_changed") return "property";
  if (triggerKind === "operation_outcome") return "outcome";
  if (triggerKind === "schedule") return "scheduled_at";
  return "state";
}

function propertyLabel(value: string): string {
  return value
    .split("_")
    .filter(Boolean)
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
    .join(" ");
}
