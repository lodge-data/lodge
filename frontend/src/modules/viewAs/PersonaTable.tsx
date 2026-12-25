import { IconAlertTriangle, IconPencil, IconUsers } from "@tabler/icons-react";
import { useMemo, useState } from "react";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { dataTable } from "@/components/ui/data-list";
import { EmptyState } from "@/components/ui/empty-state";
import { inputClass } from "@/components/ui/field";
import { IconAction } from "@/components/ui/icon-action";
import { Pill } from "@/components/ui/pill";
import { ErrorNote, Section } from "@/components/ui/section";
import { defineSourceText as i18nT } from "@/lib/i18n";
import { cn } from "@/lib/utils";
import { messageOf, type AccessContext } from "@/modules/admin/dataAccess/api";
import {
  saveExpectations,
  type CheckGroup,
  type CheckResult,
  type Expect,
  type Expectation,
} from "./checksApi";
import { PersonaInitials } from "./personaCheckParts";
import { expectText, splitPersona } from "./personaCheckText";

type Persona = CheckResult["personas"][number];
type CellState = "broken" | "drifted" | null;

/** Sticky first column: solid fills so scrolled cells never show through. */
const STICKY =
  "sticky left-0 z-[2] border-r border-border/60 bg-background group-hover/row:bg-surface-hover";
const HEAD = cn(
  dataTable.th,
  "border-b bg-surface-raised px-3 text-left align-bottom whitespace-nowrap",
);
const CELL = cn(dataTable.td, "border-b border-border/60 px-3");

/** Per-cell flags, column totals and kind names, built once per check result. */
function tableIndex(result: CheckResult) {
  const states = new Map<string, CellState>();
  for (const item of result.drift)
    states.set(`${item.persona_id}:${item.group}`, "drifted");
  for (const item of result.violations)
    states.set(`${item.persona_id}:${item.group}`, "broken");
  const totals = new Map(
    result.groups.map((group) => [
      group.key,
      Math.max(
        0,
        ...result.personas.map(
          (persona) => persona.groups[group.key]?.total ?? 0,
        ),
      ),
    ]),
  );
  const labels = new Map(
    result.groups.map((group) => [group.key, group.plural]),
  );
  return { states, totals, labels };
}

export function PersonaTable({
  result,
  context,
  editable,
  onSaved,
}: {
  result: CheckResult;
  context: AccessContext;
  editable: boolean;
  onSaved: () => void;
}) {
  const [editing, setEditing] = useState<Persona | null>(null);
  const { states, totals, labels } = useMemo(
    () => tableIndex(result),
    [result],
  );
  if (result.personas.length === 0)
    return (
      <EmptyState
        icon={IconUsers}
        title={i18nT("No personas yet")}
        description={i18nT(
          "Save personas under View as. Each one is checked from then on.",
        )}
      />
    );
  return (
    <Section
      title={i18nT("What each persona opens")}
      description={i18nT(
        "How many of each kind of record a persona can open. Amber marks a change nobody approved. Red marks a broken expectation.",
      )}
      flush
    >
      {/* Many record kinds scroll inside the card, not past it. */}
      <div className="overflow-x-auto">
        <table
          className={cn(dataTable.root, "border-separate border-spacing-0")}
          aria-label={i18nT("What each persona opens")}
        >
          <thead className={dataTable.head}>
            <tr>
              <th
                scope="col"
                className={cn(
                  HEAD,
                  "sticky left-0 z-[3] border-r border-border/60 pl-4",
                )}
              >
                {i18nT("Persona")}
              </th>
              {result.groups.map((group) => (
                <th
                  key={group.key}
                  scope="col"
                  className={cn(
                    HEAD,
                    "min-w-16 px-2.5 leading-tight whitespace-normal",
                  )}
                >
                  <span className="block first-letter:uppercase">
                    {group.plural}
                  </span>
                  <span className="mt-0.5 block whitespace-nowrap font-normal tabular-nums">
                    {i18nT("{count} total", {
                      count: totals.get(group.key) ?? 0,
                    })}
                  </span>
                </th>
              ))}
              <th scope="col" className={cn(HEAD, "pr-4")}>
                {i18nT("Expectations")}
              </th>
            </tr>
          </thead>
          <tbody>
            {result.personas.map((persona) => (
              <PersonaRow
                key={persona.id}
                persona={persona}
                groups={result.groups}
                states={states}
                labels={labels}
                editable={editable}
                onEdit={() => setEditing(persona)}
              />
            ))}
          </tbody>
        </table>
      </div>
      {result.records_on_hold > 0 ? (
        <p className="border-t px-4 py-2 text-label text-muted-foreground">
          {i18nT(
            "{count, plural, one {# record is} other {# records are}} on hold and open to no one until reviewed.",
            { count: result.records_on_hold },
          )}
        </p>
      ) : null}
      {editing ? (
        <ExpectationDialog
          persona={editing}
          groups={result.groups}
          context={context}
          onDone={(saved) => {
            setEditing(null);
            if (saved) onSaved();
          }}
        />
      ) : null}
    </Section>
  );
}

function PersonaRow({
  persona,
  groups,
  states,
  labels,
  editable,
  onEdit,
}: {
  persona: Persona;
  groups: CheckGroup[];
  states: Map<string, CellState>;
  labels: Map<string, string>;
  editable: boolean;
  onEdit: () => void;
}) {
  const { name, role } = splitPersona(persona.name);
  const cell = CELL;
  return (
    <tr className="group/row" data-testid="persona-check-row">
      <th
        scope="row"
        className={cn(cell, STICKY, "pl-4 text-left font-normal")}
      >
        <div className="flex min-w-48 items-center gap-2.5">
          <PersonaInitials label={persona.name} />
          <div className="min-w-0">
            <div className="whitespace-nowrap text-body font-medium">
              {name}
            </div>
            {role || !persona.opens_project ? (
              <div className="whitespace-nowrap text-caption text-muted-foreground">
                {[
                  role,
                  !persona.opens_project
                    ? i18nT("Cannot open this project")
                    : null,
                ]
                  .filter(Boolean)
                  .join(" · ")}
              </div>
            ) : null}
          </div>
        </div>
      </th>
      {groups.map((group) => (
        <td
          key={group.key}
          className={cn(cell, "px-1 py-1 group-hover/row:bg-surface-hover")}
        >
          <CountCell
            count={persona.groups[group.key]?.count ?? 0}
            total={persona.groups[group.key]?.total ?? 0}
            kind={group.plural}
            state={states.get(`${persona.id}:${group.key}`) ?? null}
          />
        </td>
      ))}
      <td className={cn(cell, "pr-4 group-hover/row:bg-surface-hover")}>
        <div className="flex w-full min-w-40 items-center gap-1.5">
          <div className="flex min-w-0 flex-1 flex-wrap items-center gap-1">
            {persona.expectations.length === 0 ? (
              <span className="whitespace-nowrap text-label text-muted-foreground">
                {i18nT("None set")}
              </span>
            ) : (
              persona.expectations.map((item) => (
                <Pill key={item.group}>
                  {i18nT("{kind}: {expected}", {
                    kind: labels.get(item.group) ?? item.group,
                    expected: expectText(item),
                  })}
                </Pill>
              ))
            )}
          </div>
          {editable ? (
            <IconAction
              size="compact"
              className="ml-auto"
              label={i18nT("Edit expectations for {persona}", {
                persona: persona.name,
              })}
              tooltip={i18nT("Edit expectations")}
              onClick={onEdit}
            >
              <IconPencil size={16} />
            </IconAction>
          ) : null}
        </div>
      </td>
    </tr>
  );
}

/**
 * One count on a tile shaded by its share of the total, like conditional
 * formatting in a sheet, so full and empty rows read at a glance. A flagged
 * count is shaded amber or red instead.
 */
function CountCell({
  count,
  total,
  kind,
  state,
}: {
  count: number;
  total: number;
  kind: string;
  state: CellState;
}) {
  const share = total > 0 ? Math.min(1, count / total) : 0;
  const summary = i18nT("{count} of {total}", { count, total });
  const shade =
    state || count === 0
      ? undefined
      : {
          backgroundColor: `color-mix(in oklab, var(--primary) ${Math.round(3 + share * 11)}%, transparent)`,
        };
  return (
    <div
      className={cn(
        "relative flex h-9 min-w-14 items-center justify-center gap-1 whitespace-nowrap rounded-md px-2 tabular-nums",
        state === "broken"
          ? "bg-destructive/15 font-medium text-destructive"
          : state === "drifted"
            ? "bg-amber-500/20 font-medium text-amber-800 dark:text-amber-300"
            : count === 0
              ? "text-muted-foreground/70"
              : "text-foreground",
      )}
      style={shade}
      title={i18nT("{summary} {kind}", { summary, kind })}
    >
      {state ? <IconAlertTriangle size={12} aria-hidden /> : null}
      <span aria-hidden>{count}</span>
      <span className="sr-only">{summary}</span>
    </div>
  );
}

function ExpectationDialog({
  persona,
  groups,
  context,
  onDone,
}: {
  persona: Persona;
  groups: CheckGroup[];
  context: AccessContext;
  onDone: (saved: boolean) => void;
}) {
  const [draft, setDraft] = useState<Record<string, Expectation>>(() =>
    Object.fromEntries(persona.expectations.map((item) => [item.group, item])),
  );
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const set = (group: string, expect: Expect | "", max?: number) =>
    setDraft((current) => {
      const next = { ...current };
      if (!expect) delete next[group];
      else
        next[group] =
          expect === "at_most"
            ? { group, expect, max: max ?? current[group]?.max ?? 0 }
            : { group, expect };
      return next;
    });
  const save = () => {
    setSaving(true);
    setError("");
    saveExpectations(context, persona.id, Object.values(draft))
      .then(() => onDone(true))
      .catch((e) => setError(messageOf(e)))
      .finally(() => setSaving(false));
  };
  return (
    <Dialog open onOpenChange={(open) => !open && !saving && onDone(false)}>
      <DialogContent className="sm:max-w-xl">
        <DialogHeader>
          <DialogTitle>
            {i18nT("Expectations for {persona}", { persona: persona.name })}
          </DialogTitle>
          <DialogDescription>
            {i18nT(
              "The check fails whenever this persona opens more or less than you expect here.",
            )}
          </DialogDescription>
        </DialogHeader>
        <div className="-mx-6 max-h-[55vh] divide-y divide-border/60 overflow-y-auto border-y">
          {groups.map((group) => {
            const current = draft[group.key];
            return (
              <label
                key={group.key}
                className="flex items-center gap-3 px-6 py-2 text-meta"
              >
                <span className="min-w-0 flex-1 font-medium first-letter:uppercase">
                  {group.plural}
                </span>
                {current?.expect === "at_most" ? (
                  <input
                    type="number"
                    min={0}
                    className={`${inputClass} w-20`}
                    aria-label={i18nT("Most {kind} it may open", {
                      kind: group.plural,
                    })}
                    value={current.max ?? 0}
                    onChange={(e) =>
                      set(
                        group.key,
                        "at_most",
                        Math.max(0, Math.floor(Number(e.target.value) || 0)),
                      )
                    }
                  />
                ) : null}
                <select
                  className={`${inputClass} w-36`}
                  aria-label={i18nT("Expectation for {kind}", {
                    kind: group.plural,
                  })}
                  value={current?.expect ?? ""}
                  onChange={(e) =>
                    set(group.key, e.target.value as Expect | "")
                  }
                >
                  <option value="">{i18nT("Not checked")}</option>
                  <option value="none">{i18nT("Opens none")}</option>
                  <option value="some">{i18nT("Opens some")}</option>
                  <option value="all">{i18nT("Opens all")}</option>
                  <option value="at_most">{i18nT("Opens at most")}</option>
                </select>
              </label>
            );
          })}
        </div>
        <ErrorNote>{error}</ErrorNote>
        <DialogFooter>
          <Button
            variant="ghost"
            disabled={saving}
            onClick={() => onDone(false)}
          >
            {i18nT("Cancel")}
          </Button>
          <Button disabled={saving} onClick={save}>
            {i18nT("Save and check")}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
