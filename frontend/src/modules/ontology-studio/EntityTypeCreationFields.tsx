import { IconPlus, IconX } from "@tabler/icons-react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { defineSourceText, useI18n } from "@/lib/i18n";
import { PropertyKindBadge } from "./PropertyKindBadge";
import type { EntityDraft } from "./SchemaSection";
import { PROPERTY_TYPES, isUndecided, type OntologyProperty } from "./schemaApi";

export function PropertyEditor({
  properties,
  onChange,
}: {
  properties: OntologyProperty[];
  onChange: (properties: OntologyProperty[]) => void;
}) {
  const { t: i18nT } = useI18n();
  const update = (index: number, patch: Partial<OntologyProperty>) =>
    onChange(
      properties.map((property, current) =>
        current === index ? { ...property, ...patch } : property,
      ),
    );
  return (
    <div className="space-y-2 border-t border-border pt-4">
      <div>
        <h4 className="text-sm font-medium">{i18nT("Details")}</h4>
        <p className="text-xs text-muted-foreground">
          {i18nT("Choose details that people, file pulling, and Actions can read or change.")}
        </p>
      </div>
      {properties.map((property, index) => (
        <div key={index} className="space-y-2 border border-border p-3">
          <div className="grid grid-cols-[minmax(0,1fr)_9rem_auto] items-center gap-2">
            <Input
              className="h-8"
              value={property.name}
              placeholder="property_name"
              onChange={(event) => update(index, { name: event.target.value })}
            />
            <select
              className="h-8 border border-border bg-background px-2 text-sm"
              value={property.type}
              onChange={(event) => update(index, { type: event.target.value })}
            >
              {PROPERTY_TYPES.map((type) => (
                <option key={type} value={type}>
                  {type}
                </option>
              ))}
            </select>
            <button
              type="button"
              aria-label={i18nT("Remove detail")}
              className="text-muted-foreground hover:text-foreground"
              onClick={() =>
                onChange(properties.filter((_, current) => current !== index))
              }
            >
              <IconX className="h-4 w-4" />
            </button>
          </div>
          <div className="flex items-center gap-2">
            <label className="flex items-center gap-2 text-xs text-muted-foreground">
              <input
                type="checkbox"
                checked={property.required === true}
                onChange={(event) =>
                  update(index, { required: event.target.checked })
                }
              />
              Required
            </label>
            <PropertyKindBadge
              property={property}
              undecided={isUndecided(property)}
              onChange={(temporal) => update(index, { temporal })}
            />
            {property.type === "number" ? (
              <label className="flex items-center gap-2 text-xs text-muted-foreground">
                <input
                  type="checkbox"
                  checked={property.integer === true}
                  onChange={(event) =>
                    update(index, { integer: event.target.checked })
                  }
                />
                {i18nT("Whole numbers only")}
              </label>
            ) : null}
          </div>
          {property.type === "enum" ? (
            <Input
              className="h-8"
              value={(property.enum_values ?? []).join(", ")}
              placeholder="Allowed values, comma separated"
              onChange={(event) =>
                update(index, {
                  enum_values: event.target.value
                    .split(",")
                    .map((value) => value.trim())
                    .filter(Boolean),
                })
              }
            />
          ) : null}
        </div>
      ))}
      <Button
        variant="outline"
        size="sm"
        className="h-8"
        onClick={() =>
          onChange([
            ...properties,
            { name: "", type: "string", required: false },
          ])
        }
      >
        <IconPlus className="h-3.5 w-3.5" />
        {i18nT("Add detail")}
      </Button>
    </div>
  );
}

export function WorkflowEditor({
  draft,
  onChange,
}: {
  draft: EntityDraft;
  onChange: (draft: EntityDraft) => void;
}) {
  if (draft.stratum !== "operational") {
    return (
      <div className="space-y-2">
        <h3 className="text-base font-semibold">No workflow needed</h3>
        <p className="text-sm text-muted-foreground">
          {defineSourceText("Real-world kinds describe things. Actions and stages belong to work kinds.")}
        </p>
      </div>
    );
  }
  const updateState = (
    index: number,
    patch: Partial<EntityDraft["states"][number]>,
  ) => {
    const previous = draft.states[index];
    onChange({
      ...draft,
      states: draft.states.map((state, current) =>
        current === index ? { ...state, ...patch } : state,
      ),
      initialState:
        typeof patch.name === "string" && draft.initialState === previous?.name
          ? patch.name
          : draft.initialState,
    });
  };
  return (
    <div className="space-y-4">
      <div>
        <h3 className="text-base font-semibold">
          {defineSourceText("How does this work item move through its stages?")}
        </h3>
        <p className="mt-1 text-sm text-muted-foreground">
          {defineSourceText("Work kinds need an enabled workflow and a starting stage before Actions can use them.")}
        </p>
      </div>
      <label className="flex items-center gap-2 text-sm font-medium">
        <input
          type="checkbox"
          checked={draft.operationalEnabled}
          onChange={(event) =>
            onChange({ ...draft, operationalEnabled: event.target.checked })
          }
        />
        {defineSourceText("Enable workflow")}
      </label>
      {draft.operationalEnabled ? (
        <div className="space-y-2">
          {draft.states.map((state, index) => (
            <div
              key={index}
              className="grid grid-cols-[minmax(0,1fr)_auto_auto] items-center gap-2 border border-border p-2"
            >
              <Input
                className="h-8"
                value={state.name}
                placeholder="state_name"
                onChange={(event) =>
                  updateState(index, { name: event.target.value })
                }
              />
              <label className="flex items-center gap-1.5 text-xs text-muted-foreground">
                <input
                  type="checkbox"
                  checked={state.terminal}
                  onChange={(event) =>
                    updateState(index, { terminal: event.target.checked })
                  }
                />
                Terminal
              </label>
              <button
                type="button"
                aria-label="Remove state"
                className="text-muted-foreground hover:text-foreground"
                onClick={() =>
                  onChange({
                    ...draft,
                    states: draft.states.filter(
                      (_, current) => current !== index,
                    ),
                  })
                }
              >
                <IconX className="h-4 w-4" />
              </button>
            </div>
          ))}
          <Button
            variant="outline"
            size="sm"
            className="h-8"
            onClick={() =>
              onChange({
                ...draft,
                states: [...draft.states, { name: "", terminal: false }],
              })
            }
          >
            <IconPlus className="h-3.5 w-3.5" />
            Add state
          </Button>
          <label className="block text-xs font-medium">
            Initial state
            <select
              className="mt-1 h-9 w-full border border-border bg-background px-2 text-sm"
              value={draft.initialState}
              onChange={(event) =>
                onChange({ ...draft, initialState: event.target.value })
              }
            >
              <option value="">First listed state</option>
              {draft.states
                .filter((state) => state.name.trim())
                .map((state) => (
                  <option key={state.name} value={state.name}>
                    {state.name}
                  </option>
                ))}
            </select>
          </label>
        </div>
      ) : null}
    </div>
  );
}
