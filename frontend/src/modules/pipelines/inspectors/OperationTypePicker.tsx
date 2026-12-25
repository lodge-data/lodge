import { useMemo } from "react";

import {
  effectSummary,
  stateLabelMap,
  transitionSummary,
} from "@/modules/admin/entityTypes/actionSummaries";
import { operationFormFromSummary } from "@/modules/admin/entityTypes/operationFormUtils";
import type { OperationTypeSummary } from "@/modules/admin/entityTypes/types";

import { collectTargetProperties } from "./operationContract";
import { operationTypeGroupsForPicker } from "./operationTypePickerModel";
import type {
  EntityTypeOption,
  OntologyVocabulary,
} from "./ontologyVocabulary";
import { useOntologyVocabulary } from "./ontologyVocabulary";
import { useI18n } from "@/lib/i18n";

// --- Operation picker: every governed operation in the project, labeled
// with the object type it acts on, valued by its definition ID.

export function OperationTypePicker({
  projectId,
  value,
  onChange,
  ariaLabel,
}: {
  projectId: string;
  value: unknown;
  onChange: (next: unknown) => void;
  ariaLabel: string;
}) {
  const { t: i18nT } = useI18n();
  const vocabulary = useOntologyVocabulary(projectId);
  const groups = operationTypeGroupsForPicker(vocabulary);
  const selectedId = typeof value === "string" ? value : "";
  // Resolve the chosen operation and the type that owns it, so the contract
  // card can name its inputs, effects, and state transition.
  const selected = findSelectedOperation(vocabulary, selectedId);

  return (
    <div className="space-y-2">
      <select
        aria-label={ariaLabel}
        value={selectedId}
        onChange={(event) => onChange(event.target.value || undefined)}
        className="h-9 w-full rounded-md border border-input bg-transparent px-3 text-sm outline-none dark:bg-input/30"
      >
        <option value="">{i18nT("Pick an operation…")}</option>
        {groups.map((type) => (
          <optgroup key={type.name} label={type.display_name || type.name}>
            {type.operations.map((operation) => (
              <option key={operation.id} value={operation.id}>
                {operation.display_name}
              </option>
            ))}
          </optgroup>
        ))}
      </select>
      {selected ? (
        <OperationContractCard
          operation={selected.operation}
          states={selected.states}
        />
      ) : null}
    </div>
  );
}

// Locate the picked operation and the states of the type that owns it, so the
// contract card can label its workflow transition. Plain function (not a hook)
// so React Compiler memoizes the caller cleanly.
function findSelectedOperation(
  vocabulary: OntologyVocabulary | null,
  operationId: string,
): {
  operation: OperationTypeSummary;
  states: EntityTypeOption["states"];
} | null {
  if (!operationId) return null;
  for (const type of vocabulary?.entityTypes ?? []) {
    const operation = type.operations.find((item) => item.id === operationId);
    if (operation) return { operation, states: type.states };
  }
  return null;
}

// --- Action contract: a calm, read-only summary of what the selected
// action requires and does, so operators see its inputs and effects BEFORE
// running (rather than discovering a required parameter at execution time).
// Generalizes to any action: every line derives from the action's own
// parameter/effect schema via the shared entity-type action summarizers.

function OperationContractCard({
  operation,
  states,
}: {
  operation: OperationTypeSummary;
  states: { name: string; display_name: string }[];
}) {
  const { t: i18nT } = useI18n();
  const form = useMemo(() => operationFormFromSummary(operation), [operation]);
  const labels = useMemo(() => stateLabelMap(states), [states]);
  const readProperties = useMemo(
    () => collectTargetProperties(operation.effect_schema),
    [operation],
  );
  const requiredInputs = form.inputs.filter((input) => input.required);
  const effectSentences = form.effects.map((effect) =>
    effectSummary(effect, form.inputs),
  );
  const transition = transitionSummary(
    operation.allowed_source_states ?? [],
    operation.resulting_state,
    labels,
  );

  return (
    <div className="space-y-3 rounded-md border border-border/70 bg-muted/20 p-3">
      <div className="text-caption font-semibold text-muted-foreground">
        {i18nT("Action contract")}
      </div>

      <section className="space-y-1">
        <div className="text-caption font-medium text-foreground">
          {i18nT("Operator inputs")}
        </div>
        {requiredInputs.length > 0 ? (
          <>
            <ul className="space-y-1">
              {requiredInputs.map((input) => (
                <li key={input.id} className="flex items-baseline gap-1.5">
                  <span className="text-caption text-foreground">
                    {input.label}
                  </span>
                  <code className="rounded bg-muted px-1 py-px text-caption text-muted-foreground">
                    {input.name}
                  </code>
                </li>
              ))}
            </ul>
            <p className="text-caption leading-snug text-muted-foreground">
              {i18nT(
                "These must be supplied as action parameters, or the run fails at execution.",
              )}
            </p>
          </>
        ) : (
          <p className="text-caption leading-snug text-muted-foreground">
            {i18nT(
              "No operator inputs required - this action derives its values from each target object.",
            )}
          </p>
        )}
      </section>

      <section className="space-y-1">
        <div className="text-caption font-medium text-foreground">
          {i18nT("What it does")}
        </div>
        <div className="text-caption text-muted-foreground">{transition}</div>
        {effectSentences.length > 0 ? (
          <ul className="space-y-0.5">
            {effectSentences.map((sentence, index) => (
              <li
                key={index}
                className="flex gap-1.5 text-caption leading-snug text-muted-foreground"
              >
                <span className="text-muted-foreground/60">•</span>
                <span>{sentence}</span>
              </li>
            ))}
          </ul>
        ) : null}
      </section>

      {readProperties.length > 0 ? (
        <section className="space-y-1">
          <div className="text-caption font-medium text-foreground">
            {i18nT("Reads from each object")}
          </div>
          <div className="flex flex-wrap gap-1">
            {readProperties.map((property) => (
              <code
                key={property}
                className="rounded bg-muted px-1.5 py-0.5 text-caption text-muted-foreground"
              >
                {property}
              </code>
            ))}
          </div>
        </section>
      ) : null}
    </div>
  );
}
