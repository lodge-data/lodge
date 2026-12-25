import { IconChevronRight, IconPlus, IconTrash } from "@tabler/icons-react";
import { useState } from "react";
import type { Dispatch, SetStateAction } from "react";
import { Button } from "@/components/ui/button";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";
import { effectSummary } from "./actionSummaries";
import { TextField } from "./TextField";
import type {
  EntityType,
  OperationEffectForm,
  OperationFormState,
  OperationPropertyAssignment,
} from "./types";
import { EMPTY_OPERATION_EFFECT_FORM } from "./types";
import {
  ObjectReferenceField,
  RelationshipReferenceField,
} from "./OperationReferenceFields";
import { parseObjectReference } from "./OperationReferenceModel";
import {
  isRunBindingField,
  RUN_BINDING_FIELD_LABELS,
  RUN_BINDING_FIELDS,
} from "./operationFormUtils";
import { PreservedEffectStep } from "./PreservedEffectStep";
import { TargetPropertyField } from "./TargetPropertyField";
import { defineSourceText, useI18n } from "@/lib/i18n";

export function OperationEffectEditor({
  form,
  onFormChange,
  entityTypes,
  targetEntityType,
}: {
  form: OperationFormState;
  onFormChange: Dispatch<SetStateAction<OperationFormState>>;
  entityTypes: EntityType[];
  targetEntityType: EntityType;
}) {
  const { t: i18nT } = useI18n();
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const targetProperties = propertyNames(targetEntityType);
  const propertiesByType = new Map(
    entityTypes.map((entityType) => [
      entityType.name,
      propertyNames(entityType),
    ]),
  );

  function addEffect() {
    const id = crypto.randomUUID();
    onFormChange((prev) => ({
      ...prev,
      effects: [...prev.effects, { ...EMPTY_OPERATION_EFFECT_FORM, id }],
    }));
    setExpandedId(id);
  }

  function addAssignment(effectId: string) {
    const effect = form.effects.find((item) => item.id === effectId);
    if (!effect) return;
    updateEffect(effectId, {
      propertyAssignments: [
        ...effect.propertyAssignments,
        {
          id:
            crypto.randomUUID?.() ??
            `assignment-${effectId}-${effect.propertyAssignments.length + 1}`,
          property: "",
          sourceKind: form.inputs.length ? "input" : "literal",
          source: form.inputs[0]?.name ?? "",
        },
      ],
    });
  }

  function updateAssignment(
    effectId: string,
    assignmentId: string,
    patch: Partial<OperationPropertyAssignment>,
  ) {
    const effect = form.effects.find((item) => item.id === effectId);
    if (!effect) return;
    updateEffect(effectId, {
      propertyAssignments: effect.propertyAssignments.map((assignment) =>
        assignment.id === assignmentId
          ? { ...assignment, ...patch }
          : assignment,
      ),
    });
  }

  function removeAssignment(effectId: string, assignmentId: string) {
    const effect = form.effects.find((item) => item.id === effectId);
    if (!effect) return;
    updateEffect(effectId, {
      propertyAssignments: effect.propertyAssignments.filter(
        (assignment) => assignment.id !== assignmentId,
      ),
    });
  }

  function updateEffect(id: string, patch: Partial<OperationEffectForm>) {
    onFormChange((prev) => ({
      ...prev,
      effects: prev.effects.map((effect) =>
        effect.id === id ? { ...effect, ...patch } : effect,
      ),
    }));
  }

  function removeEffect(id: string) {
    onFormChange((prev) => ({
      ...prev,
      effects: prev.effects.filter((effect) => effect.id !== id),
    }));
    setExpandedId((prev) => (prev === id ? null : prev));
  }

  return (
    <div className="rounded border border-border bg-background/70 p-2">
      <div className="mb-2 flex items-center justify-between gap-2">
        <div className="text-caption font-medium uppercase tracking-wide text-muted-foreground">
          {i18nT("What happens")}
        </div>
        <Button
          size="sm"
          variant="outline"
          className="h-7 px-2 text-xs"
          onClick={addEffect}
        >
          <IconPlus size={12} />
          {i18nT("Step")}
        </Button>
      </div>
      {form.effects.length ? (
        <div className="space-y-1">
          {form.effects.map((effect, index) => {
            const expanded = expandedId === effect.id;
            const createdRefs = createdRefsBefore(form.effects, index);
            const destinationProperties = destinationPropertiesForEffect(
              effect,
              targetProperties,
              propertiesByType,
              createdRefs,
            );
            return (
              <div
                key={effect.id}
                className="rounded border border-border bg-background"
              >
                <div className="flex items-center gap-1 pr-1">
                  <button
                    type="button"
                    className="flex min-w-0 flex-1 items-center gap-2 rounded px-2 py-1.5 text-left text-xs hover:bg-surface-hover"
                    aria-expanded={expanded}
                    onClick={() => setExpandedId(expanded ? null : effect.id)}
                  >
                    <span className="shrink-0 text-muted-foreground">
                      {index + 1}.
                    </span>
                    <span className="min-w-0 flex-1 truncate">
                      {effectSummary(effect, form.inputs)}
                    </span>
                    <IconChevronRight
                      size={14}
                      className={cn(
                        "shrink-0 text-muted-foreground transition-transform",
                        expanded && "rotate-90",
                      )}
                    />
                  </button>
                  <Tooltip>
                    <TooltipTrigger asChild>
                      <Button
                        type="button"
                        size="icon"
                        variant="ghost"
                        className="h-6 w-6 shrink-0"
                        aria-label={i18nT("Remove step {value0}", {
                          value0: index + 1,
                        })}
                        onClick={() => removeEffect(effect.id)}
                      >
                        <IconTrash size={13} />
                      </Button>
                    </TooltipTrigger>
                    <TooltipContent side="bottom">
                      {i18nT("Remove step")}
                    </TooltipContent>
                  </Tooltip>
                </div>
                {expanded && effect.preserved ? (
                  <PreservedEffectStep effect={effect.preserved} />
                ) : expanded ? (
                  <EffectFields
                    effect={effect}
                    inputs={form.inputs}
                    entityTypes={entityTypes}
                    createdRefs={createdRefs.map((item) => item.ref)}
                    targetProperties={targetProperties}
                    destinationProperties={destinationProperties}
                    onUpdate={(patch) => updateEffect(effect.id, patch)}
                    onAddAssignment={() => addAssignment(effect.id)}
                    onUpdateAssignment={(assignmentId, patch) =>
                      updateAssignment(effect.id, assignmentId, patch)
                    }
                    onRemoveAssignment={(assignmentId) =>
                      removeAssignment(effect.id, assignmentId)
                    }
                  />
                ) : null}
              </div>
            );
          })}
        </div>
      ) : (
        <p className="text-xs text-muted-foreground">
          {i18nT(
            "Add steps when this action should update fields, create objects, or change connections.",
          )}
        </p>
      )}
    </div>
  );
}

function EffectFields({
  effect,
  inputs,
  entityTypes,
  createdRefs,
  targetProperties,
  destinationProperties,
  onUpdate,
  onAddAssignment,
  onUpdateAssignment,
  onRemoveAssignment,
}: {
  effect: OperationEffectForm;
  inputs: OperationFormState["inputs"];
  entityTypes: EntityType[];
  createdRefs: string[];
  targetProperties: string[];
  destinationProperties: string[];
  onUpdate: (patch: Partial<OperationEffectForm>) => void;
  onAddAssignment: () => void;
  onUpdateAssignment: (
    assignmentId: string,
    patch: Partial<OperationPropertyAssignment>,
  ) => void;
  onRemoveAssignment: (assignmentId: string) => void;
}) {
  const { t: i18nT } = useI18n();
  const isRelationship = [
    "create_relationship",
    "update_relationship",
    "delete_relationship",
  ].includes(effect.kind);
  const hasProperties = ![
    "update_entity_state",
    "delete_relationship",
  ].includes(effect.kind);

  return (
    <div className="grid grid-cols-1 gap-2 border-t border-border p-2 sm:grid-cols-2">
      <label className="sm:col-span-2">
        <div className="mb-1 text-caption font-medium uppercase tracking-wide text-muted-foreground">
          {i18nT("This step")}
        </div>
        <select
          className="h-8 w-full rounded border border-border bg-background px-2 text-sm"
          value={effect.kind}
          onChange={(event) => onUpdate({ kind: event.target.value })}
        >
          <option value="update_target_properties">
            {i18nT("Update this object")}
          </option>
          <option value="create_entity">
            {i18nT("Create another object")}
          </option>
          <option value="update_entity">
            {i18nT("Update another object")}
          </option>
          <option value="update_entity_state">
            {i18nT("Change another object's state")}
          </option>
          <option value="create_relationship">
            {i18nT("Connect two objects")}
          </option>
          <option value="update_relationship">
            {i18nT("Update a connection")}
          </option>
          <option value="delete_relationship">
            {i18nT("Remove a connection")}
          </option>
        </select>
      </label>
      {effect.kind === "create_entity" ? (
        <>
          <TextField
            label={defineSourceText("Short name for later steps")}
            placeholder={i18nT("email_draft")}
            value={effect.ref}
            onChange={(ref) => onUpdate({ ref })}
          />
          <ObjectTypeField
            label={defineSourceText("Object type to create")}
            value={effect.entityType}
            entityTypes={entityTypes}
            onChange={(entityType) => onUpdate({ entityType })}
          />
          <p className="text-xs text-muted-foreground sm:col-span-2">
            {i18nT(
              "The short name is only for this action. Later steps can update or connect this new object.",
            )}
          </p>
          <EffectValueField
            className="sm:col-span-2"
            label={defineSourceText("Name the new object from")}
            value={effect.canonicalName}
            inputs={inputs}
            targetProperties={targetProperties}
            onChange={(canonicalName) => onUpdate({ canonicalName })}
          />
        </>
      ) : null}
      {["update_entity", "update_entity_state"].includes(effect.kind) ? (
        <>
          <ObjectReferenceField
            label={defineSourceText("Which object")}
            value={effect.entityRef}
            inputs={inputs}
            createdRefs={createdRefs}
            onChange={(entityRef) => onUpdate({ entityRef })}
          />
          <TextField
            label={defineSourceText("New state")}
            placeholder={i18nT("needs_review")}
            value={effect.state}
            onChange={(state) => onUpdate({ state })}
          />
        </>
      ) : null}
      {isRelationship ? (
        <>
          {effect.kind !== "create_relationship" ? (
            <RelationshipReferenceField
              label={defineSourceText("Which connection")}
              value={effect.relationshipRef}
              inputs={inputs}
              onChange={(relationshipRef) => onUpdate({ relationshipRef })}
            />
          ) : null}
          {effect.kind === "create_relationship" ||
          !effect.relationshipRef.trim() ? (
            <>
              <TextField
                label={defineSourceText("Connection type")}
                placeholder={i18nT("draft_for")}
                value={effect.relationshipType}
                onChange={(relationshipType) => onUpdate({ relationshipType })}
              />
              <ObjectReferenceField
                label={defineSourceText("From object")}
                value={effect.fromRef}
                inputs={inputs}
                createdRefs={createdRefs}
                onChange={(fromRef) => onUpdate({ fromRef })}
              />
              <ObjectReferenceField
                label={defineSourceText("To object")}
                value={effect.toRef}
                inputs={inputs}
                createdRefs={createdRefs}
                onChange={(toRef) => onUpdate({ toRef })}
              />
            </>
          ) : null}
        </>
      ) : null}
      {hasProperties ? (
        <div className="space-y-2 sm:col-span-2">
          <div className="flex items-center justify-between gap-2">
            <div className="text-caption font-medium uppercase tracking-wide text-muted-foreground">
              {effect.kind === "create_entity"
                ? i18nT("New object fields")
                : i18nT("Fields to set")}
            </div>
            <Button
              type="button"
              size="sm"
              variant="outline"
              className="h-7 px-2 text-xs"
              onClick={onAddAssignment}
            >
              <IconPlus size={12} />
              {i18nT("Add field")}
            </Button>
          </div>
          {effect.propertyAssignments.length ? (
            <div className="space-y-1">
              {effect.propertyAssignments.map((assignment) => (
                <AssignmentRow
                  key={assignment.id}
                  assignment={assignment}
                  inputs={inputs}
                  targetProperties={targetProperties}
                  destinationProperties={destinationProperties}
                  onUpdate={(patch) => onUpdateAssignment(assignment.id, patch)}
                  onRemove={() => onRemoveAssignment(assignment.id)}
                />
              ))}
            </div>
          ) : (
            <p className="text-xs text-muted-foreground">
              {i18nT(
                "Add fields to save action inputs, current object values, timestamps, or fixed values.",
              )}
            </p>
          )}
          {effect.propertiesText.trim() &&
          !effect.propertyAssignments.length ? (
            <details className="rounded border border-border bg-muted/20 px-2 py-1 text-xs text-muted-foreground">
              <summary className="cursor-pointer">
                {i18nT("Advanced mapping")}
              </summary>
              <pre className="mt-1 whitespace-pre-wrap font-mono">
                {effect.propertiesText}
              </pre>
            </details>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}

function EffectValueField({
  label,
  value,
  inputs,
  targetProperties,
  onChange,
  className,
}: {
  label: string;
  value: string;
  inputs: OperationFormState["inputs"];
  targetProperties: string[];
  onChange: (value: string) => void;
  className?: string;
}) {
  const { t: i18nT } = useI18n();
  const parsed = parseEffectValueSource(value);
  return (
    <div
      className={cn(
        "grid grid-cols-1 gap-2 sm:grid-cols-[12rem_minmax(0,1fr)]",
        className,
      )}
    >
      <label>
        <div className="mb-1 text-caption font-medium uppercase tracking-wide text-muted-foreground">
          {label}
        </div>
        <select
          className="h-8 w-full rounded border border-border bg-background px-2 text-sm"
          value={parsed.kind}
          onChange={(event) =>
            onChange(defaultEffectValue(event.target.value, inputs))
          }
        >
          <option value="input" disabled={!inputs.length}>
            {i18nT("Action input")}
          </option>
          <option value="target">{i18nT("Current object field")}</option>
          <option value="literal">{i18nT("Fixed text")}</option>
          <option value="now">{i18nT("Current time")}</option>
          <option value="target_id">{i18nT("This object's ID")}</option>
          <option value="operation_run_id">{i18nT("Action run ID")}</option>
          <option value="run">{i18nT("Who approved or ran it")}</option>
        </select>
      </label>
      {parsed.kind === "run" ? (
        <RunFieldSelect
          value={parsed.source}
          onChange={(field) => onChange(`run.${field}`)}
        />
      ) : parsed.kind === "input" ? (
        <label>
          <div className="mb-1 text-caption font-medium uppercase tracking-wide text-muted-foreground">
            {i18nT("Which input")}
          </div>
          <select
            className="h-8 w-full rounded border border-border bg-background px-2 text-sm"
            value={parsed.source}
            onChange={(event) =>
              onChange(event.target.value ? `$${event.target.value}` : "")
            }
          >
            <option value="">{i18nT("Choose input")}</option>
            {inputs.map((input) => (
              <option key={input.id} value={input.name}>
                {input.label || input.name}
              </option>
            ))}
          </select>
        </label>
      ) : parsed.kind === "target" ? (
        <TargetPropertyField
          label={defineSourceText("Which field")}
          value={parsed.source}
          targetProperties={targetProperties}
          onChange={(source) => onChange(source ? `target.${source}` : "")}
        />
      ) : parsed.kind === "literal" ? (
        <TextField
          label={defineSourceText("Fixed text")}
          placeholder={i18nT("Draft email")}
          value={parsed.source}
          onChange={onChange}
        />
      ) : (
        <div className="self-end rounded border border-border bg-muted/20 px-2 py-1.5 text-xs text-muted-foreground">
          {i18nT("Lodge fills this automatically when the action runs.")}
        </div>
      )}
    </div>
  );
}

function ObjectTypeField({
  label,
  value,
  entityTypes,
  onChange,
}: {
  label: string;
  value: string;
  entityTypes: EntityType[];
  onChange: (value: string) => void;
}) {
  const { t: i18nT } = useI18n();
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
        <option value="">{i18nT("Choose object type")}</option>
        {entityTypes.map((entityType) => (
          <option key={entityType.id} value={entityType.name}>
            {entityType.display_name || entityType.name}
          </option>
        ))}
      </select>
    </label>
  );
}

function AssignmentRow({
  assignment,
  inputs,
  targetProperties,
  destinationProperties,
  onUpdate,
  onRemove,
}: {
  assignment: OperationPropertyAssignment;
  inputs: OperationFormState["inputs"];
  targetProperties: string[];
  destinationProperties: string[];
  onUpdate: (patch: Partial<OperationPropertyAssignment>) => void;
  onRemove: () => void;
}) {
  const { t: i18nT } = useI18n();
  const needsSource = !["now", "target_id", "operation_run_id"].includes(
    assignment.sourceKind,
  );
  return (
    <div className="grid grid-cols-1 gap-2 rounded border border-border bg-background p-2 sm:grid-cols-[minmax(0,1fr)_9rem_minmax(0,1fr)_auto]">
      <TargetPropertyField
        label={defineSourceText("Save to field")}
        value={assignment.property}
        targetProperties={destinationProperties}
        onChange={(property) => onUpdate({ property })}
      />
      <label>
        <div className="mb-1 text-caption font-medium uppercase tracking-wide text-muted-foreground">
          {i18nT("Value")}
        </div>
        <select
          className="h-8 w-full rounded border border-border bg-background px-2 text-sm"
          value={assignment.sourceKind}
          onChange={(event) =>
            onUpdate({
              sourceKind: event.target.value,
              source: defaultSource(event.target.value, inputs),
            })
          }
        >
          <option value="input">{i18nT("Operator input")}</option>
          <option value="target">{i18nT("Current object field")}</option>
          <option value="literal">{i18nT("Fixed value")}</option>
          <option value="now">{i18nT("Current time")}</option>
          <option value="target_id">{i18nT("Object ID")}</option>
          <option value="operation_run_id">{i18nT("Action run ID")}</option>
          <option value="run">{i18nT("Who approved or ran it")}</option>
        </select>
      </label>
      {needsSource ? (
        assignment.sourceKind === "run" ? (
          <RunFieldSelect
            value={assignment.source}
            onChange={(source) => onUpdate({ source })}
          />
        ) : assignment.sourceKind === "input" ? (
          <label>
            <div className="mb-1 text-caption font-medium uppercase tracking-wide text-muted-foreground">
              {i18nT("Input")}
            </div>
            <select
              className="h-8 w-full rounded border border-border bg-background px-2 text-sm"
              value={assignment.source}
              onChange={(event) => onUpdate({ source: event.target.value })}
            >
              <option value="">{i18nT("Choose input")}</option>
              {inputs.map((input) => (
                <option key={input.id} value={input.name}>
                  {input.label || input.name}
                </option>
              ))}
            </select>
          </label>
        ) : assignment.sourceKind === "target" ? (
          <TargetPropertyField
            label={defineSourceText("Object field")}
            value={assignment.source}
            targetProperties={targetProperties}
            onChange={(source) => onUpdate({ source })}
          />
        ) : (
          <TextField
            label={defineSourceText("Value")}
            placeholder={i18nT("Cancelled by operator")}
            value={assignment.source}
            onChange={(source) => onUpdate({ source })}
          />
        )
      ) : (
        <div />
      )}
      <Tooltip>
        <TooltipTrigger asChild>
          <Button
            type="button"
            size="icon"
            variant="ghost"
            className="self-end"
            aria-label={i18nT("Remove field mapping")}
            onClick={onRemove}
          >
            <IconTrash size={14} />
          </Button>
        </TooltipTrigger>
        <TooltipContent side="bottom">
          {i18nT("Remove field mapping")}
        </TooltipContent>
      </Tooltip>
    </div>
  );
}

function RunFieldSelect({
  value,
  onChange,
}: {
  value: string;
  onChange: (field: string) => void;
}) {
  const { t: i18nT } = useI18n();
  return (
    <label>
      <div className="mb-1 text-caption font-medium uppercase tracking-wide text-muted-foreground">
        {i18nT("Run fact")}
      </div>
      <select
        className="h-8 w-full rounded border border-border bg-background px-2 text-sm"
        value={value}
        onChange={(event) => onChange(event.target.value)}
      >
        {RUN_BINDING_FIELDS.map((field) => (
          <option key={field} value={field}>
            {i18nT(RUN_BINDING_FIELD_LABELS[field])}
          </option>
        ))}
      </select>
    </label>
  );
}

function defaultSource(
  sourceKind: string,
  inputs: OperationFormState["inputs"],
): string {
  if (sourceKind === "input") return inputs[0]?.name ?? "";
  if (sourceKind === "run") return "approved_by";
  return "";
}

function parseEffectValueSource(value: string): {
  kind: string;
  source: string;
} {
  const trimmed = value.trim();
  if (trimmed.startsWith("$") && trimmed.length > 1) {
    return { kind: "input", source: trimmed.slice(1) };
  }
  if (trimmed.startsWith("target.") && trimmed.length > "target.".length) {
    return { kind: "target", source: trimmed.slice("target.".length) };
  }
  if (trimmed === "now()") return { kind: "now", source: "" };
  if (trimmed === "target_entity_id()")
    return { kind: "target_id", source: "" };
  if (trimmed === "operation_run_id()")
    return { kind: "operation_run_id", source: "" };
  if (
    trimmed.startsWith("run.") &&
    isRunBindingField(trimmed.slice("run.".length))
  ) {
    return { kind: "run", source: trimmed.slice("run.".length) };
  }
  return { kind: "literal", source: trimmed };
}

function defaultEffectValue(
  kind: string,
  inputs: OperationFormState["inputs"],
): string {
  if (kind === "input") return inputs[0]?.name ? `$${inputs[0].name}` : "";
  if (kind === "target") return "target.";
  if (kind === "now") return "now()";
  if (kind === "target_id") return "target_entity_id()";
  if (kind === "operation_run_id") return "operation_run_id()";
  if (kind === "run") return "run.approved_by";
  return "";
}

function propertyNames(entityType: EntityType): string[] {
  return entityType.properties
    .map((property) => property.name)
    .filter(
      (name): name is string => typeof name === "string" && Boolean(name),
    );
}

function createdRefsBefore(
  effects: OperationEffectForm[],
  effectIndex: number,
): Array<{ ref: string; entityType: string }> {
  return effects
    .slice(0, effectIndex)
    .filter((effect) => effect.kind === "create_entity")
    .map((effect) => ({
      ref: effect.ref.trim(),
      entityType: effect.entityType.trim(),
    }))
    .filter((effect) => Boolean(effect.ref));
}

function destinationPropertiesForEffect(
  effect: OperationEffectForm,
  targetProperties: string[],
  propertiesByType: Map<string, string[]>,
  createdRefs: Array<{ ref: string; entityType: string }>,
): string[] {
  if (effect.kind === "update_target_properties") return targetProperties;
  if (effect.kind === "create_entity") {
    return propertiesByType.get(effect.entityType.trim()) ?? [];
  }
  if (effect.kind !== "update_entity") return [];
  const parsedRef = parseObjectReference(effect.entityRef);
  if (parsedRef.kind === "target") return targetProperties;
  if (parsedRef.kind === "created") {
    const created = createdRefs.find((item) => item.ref === parsedRef.source);
    return created ? (propertiesByType.get(created.entityType) ?? []) : [];
  }
  return [];
}
