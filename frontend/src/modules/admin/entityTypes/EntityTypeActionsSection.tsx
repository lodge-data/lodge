import { IconPlus } from "@tabler/icons-react";
import type { Dispatch, SetStateAction } from "react";
import { Button } from "@/components/ui/button";
import { ActionEditor } from "./ActionEditor";
import {
  actionBadges,
  stateLabelMap,
  transitionSummary,
} from "./actionSummaries";
import type {
  EntityType,
  FormState,
  OperationFormState,
  OperationTypeSummary,
} from "./types";
import { useI18n } from "@/lib/i18n";

export function EntityTypeActionsSection({
  operations,
  entityTypes,
  targetEntityType,
  disabled,
  creatingAction,
  editingOperation,
  operationForm,
  setOperationForm,
  states,
  saving,
  onSave,
  onCreate,
  onEdit,
  onCancel,
}: {
  operations: OperationTypeSummary[];
  entityTypes: EntityType[];
  targetEntityType: EntityType;
  disabled: boolean;
  creatingAction: boolean;
  editingOperation: OperationTypeSummary | null;
  operationForm: OperationFormState;
  setOperationForm: Dispatch<SetStateAction<OperationFormState>>;
  states: FormState["operationalStates"];
  saving: boolean;
  onSave: () => void;
  onCreate: () => void;
  onEdit: (operation: OperationTypeSummary) => void;
  onCancel: () => void;
}) {
  const { t: i18nT } = useI18n();
  const stateLabels = stateLabelMap(states);

  if (creatingAction || editingOperation) {
    return (
      <ActionEditor
        key={editingOperation?.id ?? "new"}
        form={operationForm}
        onFormChange={setOperationForm}
        entityTypes={entityTypes}
        targetEntityType={targetEntityType}
        states={states}
        enabled={!disabled}
        editingOperation={editingOperation}
        saving={saving}
        onSave={onSave}
        onCancel={onCancel}
      />
    );
  }

  return (
    <div className="space-y-2">
      <div className="flex items-center justify-between gap-2">
        <p className="text-xs text-muted-foreground">
          {i18nT("Actions operators can run on this operational object.")}
        </p>
        <Button
          size="sm"
          className="h-7 px-2 text-xs"
          onClick={onCreate}
          disabled={disabled}
        >
          <IconPlus size={12} />
          {i18nT("Add action")}
        </Button>
      </div>
      {operations.length ? (
        operations.map((operation) => (
          <button
            key={operation.id}
            type="button"
            className="w-full rounded border border-border bg-background px-2.5 py-2 text-left text-xs hover:bg-surface-hover"
            onClick={() => onEdit(operation)}
          >
            <div className="flex items-center gap-2">
              <span className="font-medium">{operation.display_name}</span>
              <span className="min-w-0 text-muted-foreground">
                {transitionSummary(
                  operation.allowed_source_states ?? [],
                  operation.resulting_state,
                  stateLabels,
                )}
              </span>
            </div>
            <div className="mt-1 flex flex-wrap gap-1">
              {actionBadges(operation).map((badge) => (
                <span
                  key={badge}
                  className="rounded border border-border px-1.5 py-0.5 text-caption text-muted-foreground"
                >
                  {badge}
                </span>
              ))}
            </div>
          </button>
        ))
      ) : (
        <p className="rounded border border-dashed border-border px-3 py-4 text-center text-xs text-muted-foreground">
          {i18nT("No actions yet.")}
        </p>
      )}
    </div>
  );
}
