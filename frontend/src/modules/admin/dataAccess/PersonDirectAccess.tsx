import { defineSourceText as i18nT } from "@/lib/i18n";
import { Button } from "@/components/ui/button";
import type { AccessKey, Dimension } from "./api";
import { ToggleChip } from "@/components/ui/chip";
import { Pill } from "@/components/ui/pill";
import { Section } from "@/components/ui/section";

const toggle = (values: string[], id: string) =>
  values.includes(id)
    ? values.filter((value) => value !== id)
    : [...values, id];

/** Direct keys, whole-dimension grants and clearances for one person. */
export function PersonDirectAccess({
  dimensions,
  keys,
  direct,
  whole,
  clearances,
  editable,
  busy,
  onDirect,
  onWhole,
  onClearances,
  onSave,
}: {
  dimensions: Dimension[];
  keys: AccessKey[];
  direct: string[];
  whole: string[];
  clearances: string[];
  editable: boolean;
  busy: boolean;
  onDirect: (next: string[]) => void;
  onWhole: (next: string[]) => void;
  onClearances: (next: string[]) => void;
  onSave: () => void;
}) {
  return (
    <Section
      flush
      title={i18nT("Give access directly")}
      description={i18nT(
        "Keys and clearances granted to this person themselves, on top of what their roles and rules give.",
      )}
      actions={
        editable && (
          <Button size="sm" disabled={busy} onClick={onSave}>
            {i18nT("Save access")}
          </Button>
        )
      }
    >
      {dimensions.length === 0 && (
        <p className="px-4 py-6 text-center text-xs text-muted-foreground">
          {i18nT("No dimensions yet.")}
        </p>
      )}
      {dimensions.map((dimension) => {
        const marking = dimension.kind === "marking";
        const wholeDimension = !marking && whole.includes(dimension.id);
        const items = keys.filter((key) => key.dimension_id === dimension.id);
        return (
          <div
            key={dimension.id}
            className="border-t px-4 py-3 first:border-t-0"
          >
            <div className="mb-2 flex items-center gap-2">
              <span className="text-meta font-medium">{dimension.name}</span>
              <Pill tone={marking ? "warn" : "accent"}>
                {marking ? i18nT("Clearance") : i18nT("Matching records")}
              </Pill>
            </div>
            <div className="flex max-h-40 flex-wrap gap-1.5 overflow-y-auto">
              {!marking && (
                <ToggleChip
                  pressed={wholeDimension}
                  disabled={!editable}
                  onToggle={() => onWhole(toggle(whole, dimension.id))}
                >
                  {i18nT("All keys")}
                </ToggleChip>
              )}
              {items.map((key) => (
                <ToggleChip
                  key={key.id}
                  pressed={
                    marking
                      ? clearances.includes(key.id)
                      : direct.includes(key.id)
                  }
                  disabled={!editable || wholeDimension}
                  onToggle={() =>
                    marking
                      ? onClearances(toggle(clearances, key.id))
                      : onDirect(toggle(direct, key.id))
                  }
                >
                  {key.name}
                </ToggleChip>
              ))}
              {items.length === 0 && marking && (
                <span className="text-xs text-muted-foreground">
                  {i18nT("No labels yet.")}
                </span>
              )}
            </div>
          </div>
        );
      })}
    </Section>
  );
}
