import { IconAction } from "@/components/ui/icon-action";
import { defineSourceText as i18nT } from "@/lib/i18n";
import { IconX } from "@tabler/icons-react";
import { PredicateEditor } from "./PredicateEditor";
import type { Definition } from "./api";
import { AddButton, Section } from "@/components/ui/section";

/** Extra conditions a record must meet, one sentence row per condition. */
export function RuleConditions({
  rule,
  onChange,
  tableRows,
}: {
  rule: Definition;
  onChange: (value: Definition) => void;
  tableRows: boolean;
}) {
  const conditions = rule.selector.conditions ?? [];
  const update = (next: typeof conditions) =>
    onChange({ ...rule, selector: { ...rule.selector, conditions: next } });
  return (
    <Section
      title={i18nT("Conditions")}
      description={
        tableRows
          ? i18nT("Only rows that meet every condition get these keys.")
          : i18nT("Only records that meet every condition get these keys.")
      }
    >
      <div className="grid gap-3">
        {conditions.length === 0 && (
          <p className="text-xs text-muted-foreground">
            {tableRows
              ? i18nT("No conditions. Every row in the table matches.")
              : i18nT(
                  "No conditions. Every record of the chosen kind matches.",
                )}
          </p>
        )}
        {conditions.map((condition, index) => (
          <div key={index} className="flex items-start gap-2">
            <span className="w-10 shrink-0 pt-1.5 text-xs text-muted-foreground">
              {index === 0 ? i18nT("Where") : i18nT("And")}
            </span>
            <div className="min-w-0 flex-1">
              <PredicateEditor
                plain={tableRows}
                value={condition}
                onChange={(next) =>
                  update(
                    conditions.map((item, i) => (i === index ? next : item)),
                  )
                }
              />
            </div>
            <IconAction
              label={i18nT("Remove condition {number}", {
                number: index + 1,
              })}
              size="compact"
              className="mt-0.5"
              onClick={() => update(conditions.filter((_, i) => i !== index))}
            >
              <IconX size={14} />
            </IconAction>
          </div>
        ))}
        <AddButton
          onClick={() =>
            update([
              ...conditions,
              {
                path: tableRows ? [""] : ["properties", ""],
                operator: "equals",
                values: [],
              },
            ])
          }
        >
          {i18nT("Add condition")}
        </AddButton>
      </div>
    </Section>
  );
}
