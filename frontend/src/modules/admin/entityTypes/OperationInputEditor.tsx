import { IconPlus, IconTrash } from "@tabler/icons-react";
import type { Dispatch, SetStateAction } from "react";
import { Button } from "@/components/ui/button";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { TextField } from "./TextField";
import type { OperationFormState, OperationParameterForm } from "./types";
import { defineSourceText, useI18n } from "@/lib/i18n";

export function OperationInputEditor({
  form,
  onFormChange,
}: {
  form: OperationFormState;
  onFormChange: Dispatch<SetStateAction<OperationFormState>>;
}) {
  const { t: i18nT } = useI18n();
  function addInput() {
    const nextName = nextInputName(form.inputs);
    onFormChange((prev) => ({
      ...prev,
      inputs: [
        ...prev.inputs,
        {
          id: crypto.randomUUID?.() ?? `input-${prev.inputs.length + 1}`,
          name: nextName,
          label: titleize(nextName),
          type: "string",
          required: true,
          description: "",
        },
      ],
    }));
  }

  function updateInput(id: string, patch: Partial<OperationParameterForm>) {
    onFormChange((prev) => ({
      ...prev,
      inputs: prev.inputs.map((input) =>
        input.id === id ? { ...input, ...patch } : input,
      ),
    }));
  }

  function removeInput(id: string) {
    onFormChange((prev) => ({
      ...prev,
      inputs: prev.inputs.filter((input) => input.id !== id),
    }));
  }

  return (
    <div className="rounded border border-border bg-background/70 p-2">
      <div className="mb-2 flex items-center justify-between gap-2">
        <div className="text-caption font-medium uppercase tracking-wide text-muted-foreground">
          {i18nT("What the operator fills in")}
        </div>
        <Button
          size="sm"
          variant="outline"
          className="h-7 px-2 text-xs"
          onClick={addInput}
        >
          <IconPlus size={12} />
          {i18nT("Input")}
        </Button>
      </div>
      {form.inputs.length ? (
        <div className="space-y-2">
          {form.inputs.map((input) => (
            <div
              key={input.id}
              className="grid grid-cols-1 gap-2 rounded border border-border p-2 sm:grid-cols-[minmax(0,1fr)_minmax(0,1fr)_8rem_5rem_auto]"
            >
              <TextField
                label={defineSourceText("Name")}
                placeholder={i18nT("reason")}
                value={input.name}
                onChange={(name) => updateInput(input.id, { name })}
              />
              <TextField
                label={defineSourceText("Label")}
                placeholder={i18nT("Reason")}
                value={input.label}
                onChange={(label) => updateInput(input.id, { label })}
              />
              <label>
                <div className="mb-1 text-caption font-medium uppercase tracking-wide text-muted-foreground">
                  {i18nT("Type")}
                </div>
                <select
                  className="h-8 w-full rounded border border-border bg-background px-2 text-sm"
                  value={input.type}
                  onChange={(event) =>
                    updateInput(input.id, { type: event.target.value })
                  }
                >
                  <option value="string">{i18nT("Text")}</option>
                  <option value="number">{i18nT("Number")}</option>
                  <option value="boolean">{i18nT("Yes/no")}</option>
                  <option value="array">{i18nT("List")}</option>
                  <option value="object">{i18nT("Object")}</option>
                </select>
              </label>
              <label className="flex items-end gap-2 pb-1 text-sm">
                <input
                  type="checkbox"
                  checked={input.required}
                  onChange={(event) =>
                    updateInput(input.id, { required: event.target.checked })
                  }
                  className="accent-primary"
                />
                {i18nT("Required")}
              </label>
              <Tooltip>
                <TooltipTrigger asChild>
                  <Button
                    type="button"
                    size="icon"
                    variant="ghost"
                    className="self-end"
                    aria-label={i18nT("Remove {value0}", {
                      value0: input.label || input.name || i18nT("input"),
                    })}
                    onClick={() => removeInput(input.id)}
                  >
                    <IconTrash size={14} />
                  </Button>
                </TooltipTrigger>
                <TooltipContent side="bottom">
                  {i18nT("Remove input")}
                </TooltipContent>
              </Tooltip>
              <TextField
                className="sm:col-span-5"
                label={defineSourceText("Help text")}
                placeholder={i18nT(
                  "Shown to the operator when they run this action",
                )}
                value={input.description}
                onChange={(description) =>
                  updateInput(input.id, { description })
                }
              />
            </div>
          ))}
        </div>
      ) : (
        <p className="text-xs text-muted-foreground">
          {i18nT(
            "Add inputs when the operator should enter values before this action runs.",
          )}
        </p>
      )}
    </div>
  );
}

function nextInputName(inputs: OperationParameterForm[]): string {
  const existing = new Set(inputs.map((input) => input.name));
  const preferred = ["reason", "note", "subject", "message"].find(
    (name) => !existing.has(name),
  );
  if (preferred) return preferred;
  let index = inputs.length + 1;
  let name = `input_${index}`;
  while (existing.has(name)) {
    index += 1;
    name = `input_${index}`;
  }
  return name;
}

function titleize(value: string): string {
  return value
    .split("_")
    .filter(Boolean)
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
    .join(" ");
}
