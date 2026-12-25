import { IconArrowLeft, IconLoader2 } from "@tabler/icons-react";
import { useState } from "react";
import type { Dispatch, SetStateAction } from "react";
import { Button } from "@/components/ui/button";
import { Disclosure } from "@/components/ui/disclosure";
import { cn } from "@/lib/utils";
import { slugifyName } from "./actionSummaries";
import { EditorGroup } from "./editorBits";
import { OperationEffectEditor } from "./OperationEffectEditor";
import { OperationInputEditor } from "./OperationInputEditor";
import { TextField } from "./TextField";
import type {
  OperationalStateDefinition,
  EntityType,
  OperationFormState,
  OperationTypeSummary,
} from "./types";
import { defineSourceText, useI18n } from "@/lib/i18n";

export function ActionEditor({
  form,
  onFormChange,
  entityTypes,
  targetEntityType,
  states,
  enabled,
  editingOperation,
  saving,
  onSave,
  onCancel,
}: {
  form: OperationFormState;
  onFormChange: Dispatch<SetStateAction<OperationFormState>>;
  entityTypes: EntityType[];
  targetEntityType: EntityType;
  states: OperationalStateDefinition[];
  enabled: boolean;
  editingOperation: OperationTypeSummary | null;
  saving: boolean;
  onSave: () => void;
  onCancel: () => void;
}) {
  const { t: i18nT } = useI18n();
  const isNew = !editingOperation;
  const [nameTouched, setNameTouched] = useState(() =>
    Boolean(form.name.trim()),
  );
  const stateOptions = states.filter((state) => state.name.trim());
  const canSave =
    enabled && Boolean(form.name.trim()) && stateOptions.length > 0;

  function changeLabel(display_name: string) {
    onFormChange((prev) => ({
      ...prev,
      display_name,
      ...(isNew && !nameTouched ? { name: slugifyName(display_name) } : {}),
    }));
  }

  function toggleAllowedState(name: string, checked: boolean) {
    onFormChange((prev) => ({
      ...prev,
      allowedStates: checked
        ? [...prev.allowedStates, name]
        : prev.allowedStates.filter((state) => state !== name),
    }));
  }

  return (
    <div className="space-y-3">
      <div className="flex items-center gap-2">
        <Button
          size="sm"
          variant="ghost"
          className="h-7 shrink-0 px-2 text-xs"
          onClick={onCancel}
          disabled={saving}
        >
          <IconArrowLeft size={14} />
          {i18nT("Actions")}
        </Button>
        <div className="min-w-0 flex-1 truncate text-sm font-medium">
          {isNew
            ? form.display_name.trim() || i18nT("New action")
            : form.display_name.trim() || editingOperation.display_name}
        </div>
        <Button
          size="sm"
          className="h-7 shrink-0 px-2 text-xs"
          onClick={onSave}
          disabled={saving || !canSave}
        >
          {saving ? <IconLoader2 size={12} className="animate-spin" /> : null}
          {isNew ? i18nT("Add action") : i18nT("Save action")}
        </Button>
      </div>
      {!enabled ? (
        <p className="rounded border border-border bg-muted/30 px-2 py-1.5 text-xs text-muted-foreground">
          {i18nT("Turn the workflow on to save actions.")}
        </p>
      ) : null}
      <TextField
        label={defineSourceText("Name")}
        placeholder={i18nT("Draft email")}
        value={form.display_name}
        onChange={changeLabel}
      />
      <EditorGroup title={i18nT("When can this run")}>
        <div className="grid grid-cols-1 gap-2 sm:grid-cols-[minmax(0,1fr)_13rem]">
          <div>
            <div className="mb-1 text-caption font-medium text-muted-foreground">
              {i18nT("Runs from")}
            </div>
            <div className="flex flex-wrap gap-1">
              {stateOptions.map((state) => {
                const selected = form.allowedStates.includes(state.name);
                return (
                  <button
                    key={state.name}
                    type="button"
                    aria-pressed={selected}
                    className={cn(
                      "rounded-full border px-2 py-0.5 text-xs",
                      selected
                        ? "border-primary bg-primary text-primary-foreground"
                        : "border-border bg-background text-muted-foreground hover:text-foreground",
                    )}
                    onClick={() => toggleAllowedState(state.name, !selected)}
                  >
                    {state.display_name || state.name}
                  </button>
                );
              })}
            </div>
            <p className="mt-1 text-caption text-muted-foreground">
              {form.allowedStates.length
                ? i18nT(
                    "Operators only see this action in the selected states.",
                  )
                : i18nT(
                    "No states selected, so operators can run it from any state.",
                  )}
            </p>
          </div>
          <label>
            <div className="mb-1 text-caption font-medium text-muted-foreground">
              {i18nT("Moves to")}
            </div>
            <select
              className="h-8 w-full rounded border border-border bg-background px-2 text-sm"
              value={form.resultingState}
              onChange={(event) =>
                onFormChange((prev) => ({
                  ...prev,
                  resultingState: event.target.value,
                }))
              }
            >
              <option value="">{i18nT("No state change")}</option>
              {stateOptions.map((state) => (
                <option key={state.name} value={state.name}>
                  {state.display_name || state.name}
                </option>
              ))}
            </select>
          </label>
        </div>
      </EditorGroup>
      <OperationInputEditor form={form} onFormChange={onFormChange} />
      <OperationEffectEditor
        form={form}
        onFormChange={onFormChange}
        entityTypes={entityTypes}
        targetEntityType={targetEntityType}
      />
      <EditorGroup title={i18nT("How it runs")}>
        <div className="flex flex-wrap items-end gap-x-4 gap-y-2">
          <label className="w-48">
            <div className="mb-1 text-caption font-medium text-muted-foreground">
              {i18nT("Also triggers")}
            </div>
            <select
              className="h-8 w-full rounded border border-border bg-background px-2 text-sm"
              value={form.executionAdapter}
              onChange={(event) =>
                onFormChange((prev) => ({
                  ...prev,
                  executionAdapter: event.target.value,
                }))
              }
            >
              <option value="noop">{i18nT("Nothing external")}</option>
              <option value="notification">{i18nT("A notification")}</option>
              <option value="webhook">{i18nT("A webhook")}</option>
            </select>
          </label>
          <label className="flex items-center gap-2 pb-1.5 text-sm">
            <input
              type="checkbox"
              checked={form.requiresApproval}
              onChange={(event) =>
                onFormChange((prev) => ({
                  ...prev,
                  requiresApproval: event.target.checked,
                }))
              }
              className="accent-primary"
            />
            {i18nT("Needs approval")}
          </label>
          <label className="flex items-center gap-2 pb-1.5 text-sm">
            <input
              type="checkbox"
              checked={form.allowAutoExecute}
              onChange={(event) =>
                onFormChange((prev) => ({
                  ...prev,
                  allowAutoExecute: event.target.checked,
                }))
              }
              className="accent-primary"
            />
            {i18nT("Can run automatically")}
          </label>
        </div>
      </EditorGroup>
      <Disclosure summary={defineSourceText("Advanced")}>
        <TextField
          label={defineSourceText("Stable name")}
          placeholder={i18nT("draft_email")}
          value={form.name}
          disabled={!isNew}
          onChange={(name) => {
            setNameTouched(true);
            onFormChange((prev) => ({ ...prev, name }));
          }}
        />
        <p className="mt-1.5 text-caption text-muted-foreground">
          {isNew
            ? i18nT(
                "Saved data refers to this name. It fills in from the action name; change it only if you need a specific identifier.",
              )
            : i18nT(
                "Stable action names are migration-only so existing references move together.",
              )}
        </p>
      </Disclosure>
    </div>
  );
}
