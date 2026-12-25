import { IconPlus, IconX } from "@tabler/icons-react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { useI18n } from "@/lib/i18n";

import { PropertyKindBadge } from "./PropertyKindBadge";
import { PROPERTY_TYPES, isUndecided, type OntologyProperty } from "./schemaApi";

// Property list editor, shared by the entity and relationship inspectors.

const NO_NAMES: ReadonlySet<string> = new Set();
export function PropertyListEditor({
  properties,
  onChange,
  forEntityType = false,
  datedByGeo = NO_NAMES,
  savedNames,
}: {
  properties: OntologyProperty[];
  onChange: (next: OntologyProperty[]) => void;
  /** Entity types show each property's kind and the whole-number switch.
   *  Relationships are dated by their own validity, so they show neither. */
  forEntityType?: boolean;
  /** Coordinates a temporal lat_lon geo binding keeps as dated positions. */
  datedByGeo?: ReadonlySet<string>;
  /** Properties the saved type already has; any other property must say
   *  whether it changes over time. */
  savedNames?: ReadonlySet<string>;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const update = (index: number, patch: Partial<OntologyProperty>) =>
    onChange(properties.map((p, i) => (i === index ? { ...p, ...patch } : p)));
  return (
    <div className="space-y-1.5">
      {properties.map((property, index) => (
        <div key={index}>
          <div className="flex items-center gap-1.5">
            <Input
              aria-label={i18nT("Detail name")}
              value={property.name}
              onChange={(e) => update(index, { name: e.target.value })}
              placeholder={i18nT("property_name")}
              className="h-7 flex-1 text-xs"
            />
            <select
              aria-label={i18nT("Detail type")}
              value={property.type}
              onChange={(e) => update(index, { type: e.target.value })}
              className="h-7 rounded-md border border-border bg-background px-1.5 text-xs"
            >
              {PROPERTY_TYPES.map((t) => (
                <option key={t} value={t}>
                  {t}
                </option>
              ))}
            </select>
            <label className="flex items-center gap-1 text-[11px] text-muted-foreground">
              <input
                type="checkbox"
                aria-label={i18nT("Required detail")}
                checked={property.required === true}
                onChange={(e) => update(index, { required: e.target.checked })}
              />
              {i18nRich("req")}
            </label>
            {forEntityType && property.type === "number" ? (
              <label
                className="flex w-9 shrink-0 items-center gap-1 text-[11px] text-muted-foreground"
                title={i18nT("Whole numbers only")}
              >
                <input
                  type="checkbox"
                  aria-label={i18nT("Whole numbers only")}
                  data-testid="property-integer"
                  checked={property.integer === true}
                  onChange={(e) => update(index, { integer: e.target.checked })}
                />
                {i18nT("int")}
              </label>
            ) : forEntityType ? (
              // Keeps the columns aligned on rows that have no whole-number switch.
              <span className="w-9 shrink-0" aria-hidden="true" />
            ) : null}
            {forEntityType ? (
              <PropertyKindBadge
                property={property}
                datedByGeo={datedByGeo.has(property.name.trim())}
                undecided={isUndecided(property, savedNames, datedByGeo)}
                onChange={(temporal) => update(index, { temporal })}
              />
            ) : null}
            <Tooltip>
              <TooltipTrigger asChild>
            <button
              type="button"
              aria-label={i18nT("Remove detail")}
              onClick={() => onChange(properties.filter((_, i) => i !== index))}
              className="text-muted-foreground hover:text-foreground"
            >
              <IconX className="h-3.5 w-3.5" aria-hidden />
            </button>
              </TooltipTrigger>
              <TooltipContent>{i18nT("Remove detail")}</TooltipContent>
            </Tooltip>
          </div>
          {property.type === "enum" ? (
            <Input
              value={(property.enum_values ?? []).join(", ")}
              onChange={(e) =>
                update(index, {
                  enum_values: e.target.value.split(",").map((v) => v.trim()),
                })
              }
              placeholder={i18nT("enum values, comma separated")}
              className="mt-1 h-7 text-xs"
            />
          ) : null}
        </div>
      ))}
      <Button
        variant="outline"
        size="sm"
        className="h-7 px-2 text-xs"
        onClick={() =>
          onChange([
            ...properties,
            { name: "", type: "string", required: false },
          ])
        }
      >
        <IconPlus className="mr-1 h-3 w-3" /> {i18nT("Detail")}
      </Button>
    </div>
  );
}
