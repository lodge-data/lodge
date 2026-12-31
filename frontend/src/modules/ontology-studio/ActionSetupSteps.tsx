import type { Dispatch, SetStateAction } from "react";

import { OperationEffectEditor } from "@/modules/admin/entityTypes/OperationEffectEditor";
import { OperationInputEditor } from "@/modules/admin/entityTypes/OperationInputEditor";
import { TextField } from "@/modules/admin/entityTypes/TextField";
import {
  isOfferedInSlack,
  withSlackOffer,
} from "@/modules/admin/entityTypes/operationFormUtils";
import type {
  EntityType,
  OperationalStateDefinition,
  OperationFormState,
} from "@/modules/admin/entityTypes/types";
import { useI18n } from "@/lib/i18n";
import { cn } from "@/lib/utils";

type FormProps = {
  form: OperationFormState;
  onFormChange: Dispatch<SetStateAction<OperationFormState>>;
};

export function ActionIdentityStep({
  form,
  editing,
  onDisplayNameChange,
  onStableNameChange,
}: {
  form: OperationFormState;
  editing: boolean;
  onDisplayNameChange: (value: string) => void;
  onStableNameChange: (value: string) => void;
}) {
  return (
    <StepFrame
      title="What should operators call this action?"
      description="Use a short verb phrase that describes the outcome."
    >
      <div className="max-w-xl space-y-4">
        <TextField
          label="Action name"
          placeholder="Draft email"
          value={form.display_name}
          onChange={onDisplayNameChange}
        />
        <div>
          <TextField
            label="Stable name"
            placeholder="draft_email"
            value={form.name}
            disabled={editing}
            onChange={onStableNameChange}
          />
          <p className="mt-1 text-xs text-muted-foreground">
            Lodge uses this identifier in saved data. It is filled from the
            action name and cannot be changed after creation.
          </p>
        </div>
      </div>
    </StepFrame>
  );
}

/** A world record has no workflow states: its action runs in any case. */
export function StatelessAvailabilityStep({ typeName }: { typeName: string }) {
  const { t: i18nT } = useI18n();
  return (
    <StepFrame
      title="When should this action be available?"
      description="It is available on every record of this type."
    >
      <p className="max-w-xl text-sm text-muted-foreground">
        {i18nT(
          "{type} is a record with no workflow states, so operators can run this action on any {type} and it never changes a state. Its steps can still update the record, link it to others, and move the state of a linked workflow object.",
          { type: typeName },
        )}
      </p>
    </StepFrame>
  );
}

export function ActionAvailabilityStep({
  form,
  onFormChange,
  states,
}: FormProps & { states: OperationalStateDefinition[] }) {
  const stateOptions = states.filter((state) => state.name.trim());

  function toggleState(name: string) {
    onFormChange((current) => ({
      ...current,
      allowedStates: current.allowedStates.includes(name)
        ? current.allowedStates.filter((state) => state !== name)
        : [...current.allowedStates, name],
    }));
  }

  return (
    <StepFrame
      title="When should this action be available?"
      description="Choose where it appears and whether running it advances the object's workflow."
    >
      <div className="space-y-5">
        <fieldset>
          <legend className="text-sm font-medium">
            Operators can run it from
          </legend>
          <p className="mt-1 text-xs text-muted-foreground">
            Leave every state unselected to make the action available from any
            state.
          </p>
          <div className="mt-3 grid grid-cols-1 border border-border sm:grid-cols-2">
            {stateOptions.map((state) => {
              const selected = form.allowedStates.includes(state.name);
              return (
                <label
                  key={state.name}
                  className={cn(
                    "flex cursor-pointer items-start gap-3 border-b border-border px-3 py-3 last:border-b-0 sm:odd:border-r",
                    selected && "bg-surface-selected",
                  )}
                >
                  <input
                    type="checkbox"
                    className="mt-0.5 accent-primary"
                    checked={selected}
                    onChange={() => toggleState(state.name)}
                  />
                  <span className="min-w-0">
                    <span className="block text-sm font-medium">
                      {state.display_name || state.name}
                    </span>
                    {state.description ? (
                      <span className="mt-0.5 block text-xs text-muted-foreground">
                        {state.description}
                      </span>
                    ) : null}
                  </span>
                </label>
              );
            })}
          </div>
        </fieldset>
        <label className="block max-w-md">
          <span className="text-sm font-medium">After it runs</span>
          <select
            className="mt-2 h-9 w-full border border-border bg-background px-2 text-sm"
            value={form.resultingState}
            onChange={(event) =>
              onFormChange((current) => ({
                ...current,
                resultingState: event.target.value,
              }))
            }
          >
            <option value="">Keep the current state</option>
            {stateOptions.map((state) => (
              <option key={state.name} value={state.name}>
                Move to {state.display_name || state.name}
              </option>
            ))}
          </select>
        </label>
      </div>
    </StepFrame>
  );
}

export function ActionInputsStep(props: FormProps) {
  const { t: i18nT } = useI18n();
  return (
    <StepFrame
      title="What must the operator provide?"
      description="Add only values that must be entered at run time. Leave this empty if the action needs no operator input."
    >
      <OperationInputEditor {...props} />
      <label className="flex items-start gap-3 border border-border p-3">
        <input
          type="checkbox"
          className="mt-0.5 accent-primary"
          checked={isOfferedInSlack(props.form)}
          onChange={(event) => {
            const offered = event.target.checked;
            props.onFormChange((current) => withSlackOffer(current, offered));
          }}
        />
        <span className="min-w-0">
          <span className="block text-sm font-medium">
            {i18nT("Show in Slack")}
          </span>
          <span className="mt-0.5 block text-xs text-muted-foreground">
            {i18nT(
              "People can type /lodge in Slack and fill in this action as a form. It runs with their own access in Lodge. To try it on a branch, type /lodge and the branch's name.",
            )}
          </span>
        </span>
      </label>
    </StepFrame>
  );
}

export function ActionEffectsStep({
  form,
  onFormChange,
  entityTypes,
  target,
}: FormProps & { entityTypes: EntityType[]; target: EntityType }) {
  return (
    <StepFrame
      title="What should Lodge change?"
      description="Add the ordered changes this action makes to objects or connections. Leave this empty when an external trigger does all the work."
    >
      <OperationEffectEditor
        form={form}
        onFormChange={onFormChange}
        entityTypes={entityTypes}
        targetEntityType={target}
      />
    </StepFrame>
  );
}

function StepFrame({
  title,
  description,
  children,
}: {
  title: string;
  description: string;
  children: React.ReactNode;
}) {
  return (
    <div className="space-y-5">
      <div>
        <h3 className="text-base font-semibold">{title}</h3>
        <p className="mt-1 max-w-2xl text-sm text-muted-foreground">
          {description}
        </p>
      </div>
      {children}
    </div>
  );
}
