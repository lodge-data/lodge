import { defineSourceText as i18nT } from "@/lib/i18n";
import { operations, operationName, type Operation } from "./api";
import { ToggleChip } from "@/components/ui/chip";

export function Operations({
  value,
  onChange,
}: {
  value: Operation[];
  onChange: (value: Operation[]) => void;
}) {
  return (
    <fieldset className="flex min-w-0 flex-col gap-1.5">
      <legend className="mb-1.5 text-xs font-medium">
        {i18nT("Require this clearance for")}
      </legend>
      <div className="flex flex-wrap gap-1.5">
        {operations.map((operation) => {
          const on = value.includes(operation);
          return (
            <ToggleChip
              key={operation}
              pressed={on}
              onToggle={() =>
                onChange(
                  on
                    ? value.filter((item) => item !== operation)
                    : [...value, operation],
                )
              }
            >
              {operationName(operation)}
            </ToggleChip>
          );
        })}
      </div>
      <span className="text-caption leading-4 text-muted-foreground">
        {i18nT(
          "People without clearance cannot do these things with a marked record.",
        )}
      </span>
    </fieldset>
  );
}
