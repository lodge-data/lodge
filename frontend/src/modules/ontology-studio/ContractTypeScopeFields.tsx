import {
  MultiSelectPopover,
  type MultiSelectOption,
} from "@/components/ui/multi-select-popover";
import type { ContractDraft } from "@/modules/admin/ontologyCompleteness/types";
import { defineText, useI18n } from "@/lib/i18n";

type Scope = "selected" | "unbounded";
export function ContractTypeScopeFields({
  draft,
  entityOptions,
  relationshipOptions,
  disabled,
  onChange,
}: {
  draft: ContractDraft;
  entityOptions: MultiSelectOption[];
  relationshipOptions: MultiSelectOption[];
  disabled: boolean;
  onChange: (patch: Partial<ContractDraft>) => void;
}) {
  const { t } = useI18n();
  return (
    <>
      <TypeScopeField
        label={t(defineText("Kinds"))}
        scopeLabel={t(defineText("Kind selection"))}
        scope={draft.entityTypeScope ?? "selected"}
        selected={draft.allowedEntityTypes}
        options={entityOptions}
        disabled={disabled}
        ariaLabel={t(defineText("Select kinds to pull"))}
        onScopeChange={(entityTypeScope) => onChange({ entityTypeScope })}
        onSelectedChange={(allowedEntityTypes) =>
          onChange({ allowedEntityTypes })
        }
      />
      <TypeScopeField
        label={t(defineText("Link kinds"))}
        scopeLabel={t(defineText("Link kind selection"))}
        scope={draft.relationshipTypeScope ?? "selected"}
        selected={draft.allowedRelationshipTypes}
        options={relationshipOptions}
        disabled={disabled || draft.mode !== "entities_and_relationships"}
        ariaLabel={t(defineText("Select link kinds to pull"))}
        onScopeChange={(relationshipTypeScope) =>
          onChange({ relationshipTypeScope })
        }
        onSelectedChange={(allowedRelationshipTypes) =>
          onChange({ allowedRelationshipTypes })
        }
      />
    </>
  );
}

function TypeScopeField({
  label,
  scopeLabel,
  scope,
  selected,
  options,
  disabled,
  ariaLabel,
  onScopeChange,
  onSelectedChange,
}: {
  label: string;
  scopeLabel: string;
  scope: Scope;
  selected: string[];
  options: MultiSelectOption[];
  disabled: boolean;
  ariaLabel: string;
  onScopeChange: (scope: Scope) => void;
  onSelectedChange: (types: string[]) => void;
}) {
  const { t } = useI18n();
  return (
    <div className="grid gap-1.5 text-sm">
      <span className="font-medium">{label}</span>
      <select
        aria-label={scopeLabel}
        value={scope}
        disabled={disabled}
        className="h-8 w-full min-w-0 rounded border border-border bg-background px-2 text-xs"
        onChange={(event) => onScopeChange(event.target.value as Scope)}
      >
        <option value="selected">{t(defineText("Only selected kinds"))}</option>
        <option value="unbounded">{t(defineText("Allow any kind"))}</option>
      </select>
      {scope === "selected" ? (
        <MultiSelectPopover
          options={options}
          selected={selected}
          onChange={onSelectedChange}
          allLabel={t(defineText("Select kinds"))}
          emptyMessage={t(defineText("No kinds defined"))}
          ariaLabel={ariaLabel}
          disabled={disabled}
        />
      ) : (
        <p className="text-xs text-muted-foreground">
          {t(
            defineText("Kinds not yet in the Data Map are held for review before becoming items or links."),
          )}
        </p>
      )}
    </div>
  );
}
