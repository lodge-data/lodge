import { SuggestedInput } from "./SuggestedInput";
import { useFieldSuggestions } from "./fieldSuggestions";
import { IconAction } from "@/components/ui/icon-action";
import { defineSourceText as i18nT } from "@/lib/i18n";
import { IconChevronRight, IconPlus, IconX } from "@tabler/icons-react";
import { cn } from "@/lib/utils";
import { fieldClass } from "@/components/ui/field";

/** A property path shown inline: "Record property  name  >  nested". */
export function PathEditor({
  value,
  onChange,
  label,
  record = false,
  claim = false,
}: {
  value: string[];
  onChange: (value: string[]) => void;
  label: string;
  record?: boolean;
  claim?: boolean;
}) {
  const fields = useFieldSuggestions();
  const property = record && value[0] === "properties";
  const parts = property ? value.slice(1) : value;
  const segments = parts.length ? parts : [""];
  const change = (next: string[]) =>
    onChange(property ? ["properties", ...next] : next);
  return (
    <div className="flex min-w-0 flex-wrap items-center gap-1.5">
      {record && (
        <select
          className={cn(fieldClass, "w-auto")}
          aria-label={i18nT("Property location")}
          value={property ? "property" : "record"}
          onChange={(event) =>
            onChange(
              event.target.value === "property"
                ? ["properties", ...segments]
                : segments,
            )
          }
        >
          <option value="property">{i18nT("Record property")}</option>
          <option value="record">{i18nT("Record information")}</option>
        </select>
      )}
      {segments.map((segment, index) => (
        <span key={index} className="flex min-w-0 items-center gap-1">
          {index > 0 && (
            <IconChevronRight
              size={13}
              className="shrink-0 text-muted-foreground"
            />
          )}
          <SuggestedInput
            choices={
              claim
                ? []
                : record && !property
                  ? [
                      { id: "name", name: "Name" },
                      { id: "entity_type", name: "Record type" },
                      { id: "id", name: "Record identifier" },
                    ]
                  : fields.properties
            }
            className={cn(fieldClass, "w-36")}
            aria-label={`${label} ${index + 1}`}
            value={segment}
            placeholder={index === 0 ? label : i18nT("Nested property")}
            onValueChange={(next) =>
              change(segments.map((part, at) => (at === index ? next : part)))
            }
          />
          {segments.length > 1 && (
            <IconAction
              label={i18nT("Remove {label} {number}", {
                label,
                number: index + 1,
              })}
              size="compact"
              onClick={() => change(segments.filter((_, at) => at !== index))}
            >
              <IconX size={13} />
            </IconAction>
          )}
        </span>
      ))}
      <button
        type="button"
        className="inline-flex h-7 items-center gap-1 rounded-lg px-1.5 text-xs font-medium text-primary hover:bg-primary/8 focus-visible:ring-2 focus-visible:ring-ring/50 focus-visible:outline-none"
        onClick={() => change([...segments, ""])}
      >
        <IconPlus size={12} stroke={2.25} />
        {i18nT("Nested property")}
      </button>
    </div>
  );
}
