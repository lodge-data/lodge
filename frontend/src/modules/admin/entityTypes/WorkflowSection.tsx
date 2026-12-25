import {
  IconChevronDown,
  IconChevronRight,
  IconPlus,
  IconTrash,
} from "@tabler/icons-react";
import { useState } from "react";
import type { Dispatch, SetStateAction } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Disclosure } from "@/components/ui/disclosure";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { slugifyName } from "./actionSummaries";
import { EmptyState } from "./editorBits";
import {
  withAddedState,
  withRemovedState,
  withUpdatedState,
  withWorkflowEnabled,
} from "./formUtils";
import { ColorField, TextField } from "./TextField";
import type { FormState, OperationalStateDefinition } from "./types";
import { defineSourceText, useI18n } from "@/lib/i18n";

export function WorkflowSection({
  form,
  onChange,
  typeLabel,
}: {
  form: FormState;
  onChange: Dispatch<SetStateAction<FormState>>;
  typeLabel: string;
}) {
  const { t: i18nT } = useI18n();
  const [expandedIndex, setExpandedIndex] = useState<number | null>(null);
  const [autoNamed, setAutoNamed] = useState<ReadonlySet<number>>(new Set());

  if (!form.operationalEnabled) {
    return (
      <EmptyState
        message={defineSourceText("No lifecycle states yet. States let operators mark each {value0} as New, Contacted, Approved, or another project-specific status.", { value0: typeLabel })}
      >
        <Button
          size="sm"
          onClick={() => onChange((prev) => withWorkflowEnabled(prev, true))}
        >
          <IconPlus size={14} />
          {i18nT("Add workflow")}
        </Button>
      </EmptyState>
    );
  }

  const stateOptions = form.operationalStates.filter((state) =>
    state.name.trim(),
  );

  function addState() {
    const newIndex = form.operationalStates.length;
    onChange((prev) => withAddedState(prev));
    setAutoNamed((prev) => new Set(prev).add(newIndex));
    setExpandedIndex(newIndex);
  }

  function changeLabel(index: number, display_name: string) {
    const auto = autoNamed.has(index);
    onChange((prev) => {
      const fallback = prev.operationalStates[index]?.name ?? "";
      const patch = auto
        ? { display_name, name: slugifyName(display_name) || fallback }
        : { display_name };
      return withUpdatedState(prev, index, patch);
    });
  }

  function changeName(index: number, name: string) {
    setAutoNamed((prev) => {
      const next = new Set(prev);
      next.delete(index);
      return next;
    });
    onChange((prev) => withUpdatedState(prev, index, { name }));
  }

  function removeState(index: number) {
    onChange((prev) => withRemovedState(prev, index));
    setAutoNamed((prev) => {
      const next = new Set<number>();
      for (const item of prev) {
        if (item < index) next.add(item);
        else if (item > index) next.add(item - 1);
      }
      return next;
    });
    setExpandedIndex((prev) => {
      if (prev === null || prev === index) return null;
      return prev > index ? prev - 1 : prev;
    });
  }

  return (
    <div className="space-y-3">
      <label className="flex items-center gap-2 text-xs">
        <span className="shrink-0 text-muted-foreground">
          {i18nT("New items start in")}
        </span>
        <select
          className="h-7 min-w-0 rounded border border-border bg-background px-2 text-xs"
          value={form.initialState}
          onChange={(event) =>
            onChange((prev) => ({ ...prev, initialState: event.target.value }))
          }
        >
          {stateOptions.map((state) => (
            <option key={state.name} value={state.name}>
              {state.display_name || state.name}
            </option>
          ))}
        </select>
      </label>
      <div className="space-y-1">
        {form.operationalStates.map((state, index) =>
          expandedIndex === index ? (
            <StateEditor
              key={index}
              state={state}
              isStart={form.initialState === state.name}
              canRemove={form.operationalStates.length > 1}
              onCollapse={() => setExpandedIndex(null)}
              onChangeLabel={(label) => changeLabel(index, label)}
              onChangeName={(name) => changeName(index, name)}
              onPatch={(patch) =>
                onChange((prev) => withUpdatedState(prev, index, patch))
              }
              onRemove={() => removeState(index)}
            />
          ) : (
            <button
              key={index}
              type="button"
              className="flex w-full items-center gap-2 rounded border border-border bg-background px-2.5 py-1.5 text-left text-xs hover:bg-surface-hover"
              aria-expanded={false}
              onClick={() => setExpandedIndex(index)}
            >
              <StateDot color={state.color} />
              <span className="shrink-0 truncate font-medium">
                {state.display_name?.trim() ||
                  state.name ||
                  i18nT("Untitled state")}
              </span>
              <StateBadges
                isStart={form.initialState === state.name}
                isFinal={Boolean(state.terminal)}
              />
              {state.description?.trim() ? (
                <span className="min-w-0 truncate text-muted-foreground">
                  {state.description}
                </span>
              ) : null}
              <IconChevronRight
                size={14}
                className="ml-auto shrink-0 text-muted-foreground"
              />
            </button>
          ),
        )}
      </div>
      <div className="flex items-center justify-between gap-2">
        <Button
          size="sm"
          variant="outline"
          className="h-7 px-2 text-xs"
          onClick={addState}
        >
          <IconPlus size={12} />
          {i18nT("Add state")}
        </Button>
        <Button
          size="sm"
          variant="ghost"
          className="h-7 px-2 text-xs text-muted-foreground"
          onClick={() => onChange((prev) => withWorkflowEnabled(prev, false))}
        >
          {i18nT("Turn off workflow")}
        </Button>
      </div>
      <p className="text-xs text-muted-foreground">
        {i18nT(
          "States are kept if you turn the workflow off. Operator actions are defined in Operations workspaces.",
        )}
      </p>
    </div>
  );
}

function StateEditor({
  state,
  isStart,
  canRemove,
  onCollapse,
  onChangeLabel,
  onChangeName,
  onPatch,
  onRemove,
}: {
  state: OperationalStateDefinition;
  isStart: boolean;
  canRemove: boolean;
  onCollapse: () => void;
  onChangeLabel: (label: string) => void;
  onChangeName: (name: string) => void;
  onPatch: (patch: Partial<OperationalStateDefinition>) => void;
  onRemove: () => void;
}) {
  const { t: i18nT } = useI18n();
  return (
    <div className="rounded border border-border bg-background">
      <div className="flex items-center gap-1 pr-1">
        <button
          type="button"
          className="flex min-w-0 flex-1 items-center gap-2 rounded px-2.5 py-1.5 text-left text-xs hover:bg-surface-hover"
          aria-expanded
          onClick={onCollapse}
        >
          <StateDot color={state.color} />
          <span className="shrink-0 truncate font-medium">
            {state.display_name?.trim() ||
              state.name ||
              i18nT("Untitled state")}
          </span>
          <StateBadges isStart={isStart} isFinal={Boolean(state.terminal)} />
          <IconChevronDown
            size={14}
            className="ml-auto shrink-0 text-muted-foreground"
          />
        </button>
        <Tooltip>
          <TooltipTrigger asChild>
            <Button
              type="button"
              size="icon"
              variant="ghost"
              className="h-6 w-6 shrink-0"
              aria-label={i18nT("Remove {value0}", {
                value0: state.display_name || state.name || i18nT("state"),
              })}
              onClick={onRemove}
              disabled={!canRemove}
            >
              <IconTrash size={13} />
            </Button>
          </TooltipTrigger>
          <TooltipContent side="bottom">{i18nT("Remove state")}</TooltipContent>
        </Tooltip>
      </div>
      <div className="space-y-2 border-t border-border p-2">
        <div className="grid grid-cols-1 gap-2 sm:grid-cols-[minmax(0,1fr)_10rem_auto]">
          <TextField
            label={defineSourceText("Label")}
            placeholder={i18nT("Qualified")}
            value={state.display_name || ""}
            onChange={onChangeLabel}
          />
          <ColorField
            label={defineSourceText("Color")}
            placeholder={i18nT("#16a34a")}
            value={state.color || ""}
            onChange={(color) => onPatch({ color })}
          />
          <label className="flex items-end gap-2 pb-1.5 text-sm">
            <input
              type="checkbox"
              checked={Boolean(state.terminal)}
              onChange={(event) => onPatch({ terminal: event.target.checked })}
              className="accent-primary"
            />
            {i18nT("Final")}
          </label>
        </div>
        <TextField
          label={defineSourceText("Note for operators")}
          placeholder={i18nT("What this state means")}
          value={state.description || ""}
          onChange={(description) => onPatch({ description })}
        />
        <Disclosure summary={defineSourceText("Advanced")}>
          <TextField
            label={defineSourceText("Stable name")}
            placeholder={i18nT("qualified")}
            value={state.name}
            onChange={onChangeName}
          />
          <p className="mt-1.5 text-caption text-muted-foreground">
            {i18nT(
              "Saved items and actions refer to this name. Renaming it here does not update existing items; use Ontology Migration for that.",
            )}
          </p>
        </Disclosure>
      </div>
    </div>
  );
}

function StateDot({ color }: { color?: string }) {
  const value = color?.trim();
  return (
    <span
      aria-hidden
      className="h-2.5 w-2.5 shrink-0 rounded-full border border-border"
      style={value ? { backgroundColor: value } : undefined}
    />
  );
}

function StateBadges({
  isStart,
  isFinal,
}: {
  isStart: boolean;
  isFinal: boolean;
}) {
  const { t: i18nT } = useI18n();
  return (
    <>
      {isStart ? (
        <Badge
          variant="outline"
          className="shrink-0 px-1.5 py-0 text-caption font-normal text-muted-foreground"
        >
          {i18nT("Start")}
        </Badge>
      ) : null}
      {isFinal ? (
        <Badge
          variant="outline"
          className="shrink-0 px-1.5 py-0 text-caption font-normal text-muted-foreground"
        >
          {i18nT("Final")}
        </Badge>
      ) : null}
    </>
  );
}
