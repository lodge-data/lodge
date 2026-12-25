import type { ReactNode } from "react";

import { TextField } from "./TextField";
import { parseObjectReference } from "./OperationReferenceModel";
import type { OperationFormState } from "./types";
import { defineSourceText, useI18n } from "@/lib/i18n";

type Inputs = OperationFormState["inputs"];

export function RelationshipReferenceField({
  label,
  value,
  inputs,
  onChange,
}: {
  label: string;
  value: string;
  inputs: Inputs;
  onChange: (value: string) => void;
}) {
  const { t: i18nT } = useI18n();
  const inputName = value.startsWith("param:")
    ? value.slice("param:".length)
    : "";
  const mode = inputName ? "input" : "objects";
  return (
    <div className="grid grid-cols-1 gap-2 sm:col-span-2 sm:grid-cols-[12rem_minmax(0,1fr)]">
      <SelectField
        label={label}
        value={mode}
        onChange={(next) => {
          onChange(
            next === "input" && inputs[0] ? `param:${inputs[0].name}` : "",
          );
        }}
      >
        <option value="objects">
          {i18nT("Find by the connected objects below")}
        </option>
        <option value="input" disabled={!inputs.length}>
          {i18nT("Provided as an action input")}
        </option>
      </SelectField>
      {mode === "input" ? (
        <InputSelect inputs={inputs} value={inputName} onChange={onChange} />
      ) : (
        <Hint>
          {i18nT("Choose the connection type and the two connected objects.")}
        </Hint>
      )}
    </div>
  );
}

export function ObjectReferenceField({
  label,
  value,
  inputs,
  createdRefs,
  onChange,
}: {
  label: string;
  value: string;
  inputs: Inputs;
  createdRefs: string[];
  onChange: (value: string) => void;
}) {
  const { t: i18nT } = useI18n();
  const parsed = parseObjectReference(value);
  return (
    <div className="grid grid-cols-1 gap-2 sm:grid-cols-[12rem_minmax(0,1fr)]">
      <SelectField
        label={label}
        value={parsed.kind}
        onChange={(kind) =>
          onChange(defaultObjectReference(kind, inputs, createdRefs))
        }
      >
        <option value="target">{i18nT("This object")}</option>
        <option value="created" disabled={!createdRefs.length}>
          {i18nT("Object from earlier step")}
        </option>
        <option value="param" disabled={!inputs.length}>
          {i18nT("Object from action input")}
        </option>
        <option value="custom">{i18nT("Legacy reference")}</option>
      </SelectField>
      {parsed.kind === "created" ? (
        <SelectField
          label={defineSourceText("Earlier step")}
          value={parsed.source}
          onChange={(ref) => onChange(ref ? `created:${ref}` : "")}
        >
          <option value="">{i18nT("Choose step")}</option>
          {createdRefs.map((ref) => (
            <option key={ref} value={ref}>
              {ref}
            </option>
          ))}
        </SelectField>
      ) : parsed.kind === "param" ? (
        <InputSelect
          inputs={inputs}
          value={parsed.source}
          onChange={onChange}
        />
      ) : parsed.kind === "custom" ? (
        <TextField
          label={defineSourceText("Legacy reference")}
          placeholder={i18nT("Stored internal reference")}
          value={parsed.source}
          onChange={onChange}
        />
      ) : (
        <Hint>{i18nT("Uses the object this action is running on.")}</Hint>
      )}
    </div>
  );
}

function InputSelect({
  inputs,
  value,
  onChange,
}: {
  inputs: Inputs;
  value: string;
  onChange: (value: string) => void;
}) {
  const { t: i18nT } = useI18n();
  return (
    <SelectField
      label={defineSourceText("Action input")}
      value={value}
      onChange={(name) => onChange(name ? `param:${name}` : "")}
    >
      <option value="">{i18nT("Choose input")}</option>
      {inputs.map((input) => (
        <option key={input.id} value={input.name}>
          {input.label || input.name}
        </option>
      ))}
    </SelectField>
  );
}

function SelectField({
  label,
  value,
  onChange,
  children,
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  children: ReactNode;
}) {
  return (
    <label>
      <div className="mb-1 text-caption font-medium uppercase tracking-wide text-muted-foreground">
        {label}
      </div>
      <select
        className="h-8 w-full rounded border border-border bg-background px-2 text-sm"
        value={value}
        onChange={(event) => onChange(event.target.value)}
      >
        {children}
      </select>
    </label>
  );
}

function Hint({ children }: { children: ReactNode }) {
  return (
    <div className="self-end rounded border border-border bg-muted/20 px-2 py-1.5 text-xs text-muted-foreground">
      {children}
    </div>
  );
}

function defaultObjectReference(
  kind: string,
  inputs: Inputs,
  createdRefs: string[],
): string {
  if (kind === "created")
    return createdRefs[0] ? `created:${createdRefs[0]}` : "";
  if (kind === "param") return inputs[0]?.name ? `param:${inputs[0].name}` : "";
  if (kind === "custom") return "";
  return "target";
}
