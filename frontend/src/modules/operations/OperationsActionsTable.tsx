import { useMemo, useState } from "react";
import { IconPlus, IconSearch } from "@tabler/icons-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { cn } from "@/lib/utils";
import {
  actionAutomationText,
  actionEffectText,
  actionSearchText,
  actionTransitionText,
  targetDisplayName,
  type ObjectWorkbenchModel,
} from "./operationsWorkbenchModel";
import type { ActionNode, ObjectNode, WorldNode } from "./types";
import { useI18n } from "@/lib/i18n";

export function OperationsActionsTable({
  objects,
  actions,
  targets,
  selectedActionName,
  onEditAction,
  onNewAction,
}: {
  objects: ObjectWorkbenchModel[];
  actions: ActionNode[];
  targets: Map<string, ObjectNode | WorldNode>;
  selectedActionName: string | null;
  onEditAction: (action: ActionNode) => void;
  onNewAction: () => void;
}) {
  const { t: i18nT } = useI18n();
  const [query, setQuery] = useState("");
  const objectByName = useMemo(
    () => new Map(objects.map((item) => [item.object.name, item.object])),
    [objects],
  );
  const normalizedQuery = query.trim().toLowerCase();
  const visibleActions = normalizedQuery
    ? actions.filter((action) =>
        actionSearchText(
          action,
          targetDisplayName(action.target_entity_type, targets),
        ).includes(normalizedQuery),
      )
    : actions;

  return (
    <section className="flex min-h-0 flex-1 flex-col bg-background">
      <header className="flex h-10 shrink-0 items-center gap-2 border-b border-border px-3">
        <span className="shrink-0 text-xs font-medium">{i18nT("Actions")}</span>
        <label className="relative block min-w-0 max-w-sm flex-1">
          <IconSearch className="pointer-events-none absolute left-2 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground" />
          <Input
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder={i18nT("Find action")}
            className="h-8 pl-7 text-xs"
          />
        </label>
        <Button size="sm" className="h-7 shrink-0" onClick={onNewAction}>
          <IconPlus className="h-3.5 w-3.5" />
          {i18nT("New action")}
        </Button>
      </header>
      <div className="min-h-0 flex-1 overflow-y-auto p-3">
        {visibleActions.length ? (
          <div className="overflow-hidden rounded-lg border border-border">
            <div className="grid grid-cols-[1.2fr_0.9fr_1.2fr_1fr_auto] gap-3 border-b border-border bg-muted/40 px-3 py-2 text-caption font-medium uppercase tracking-wide text-muted-foreground">
              <div>{i18nT("Action")}</div>
              <div>{i18nT("Object")}</div>
              <div>{i18nT("Transition")}</div>
              <div>{i18nT("Effects")}</div>
              <div className="text-right">{i18nT("Open")}</div>
            </div>
            {visibleActions.map((action) => {
              const target =
                targets.get(action.target_entity_type) ??
                objectByName.get(action.target_entity_type) ??
                null;
              return (
                <div
                  key={action.name}
                  className={cn(
                    "grid grid-cols-[1.2fr_0.9fr_1.2fr_1fr_auto] items-center gap-3 border-b border-border px-3 py-2 text-xs last:border-b-0",
                    selectedActionName === action.name && "bg-surface-selected",
                  )}
                >
                  <div className="min-w-0">
                    <div className="font-medium leading-snug">
                      {action.display_name}
                    </div>
                    <div className="text-caption text-muted-foreground">
                      {actionAutomationText(action)}
                    </div>
                  </div>
                  <div className="min-w-0 text-muted-foreground">
                    {target?.display_name ??
                      targetDisplayName(action.target_entity_type, targets)}
                  </div>
                  <div className="min-w-0 text-muted-foreground">
                    {actionTransitionText(action, target)}
                  </div>
                  <div className="min-w-0 text-muted-foreground">
                    {actionEffectText(action, targets)}
                  </div>
                  <div className="flex justify-end gap-2">
                    <Button
                      size="sm"
                      className="h-7 px-2 text-xs"
                      onClick={() => onEditAction(action)}
                    >
                      {i18nT("Edit")}
                    </Button>
                  </div>
                </div>
              );
            })}
          </div>
        ) : (
          <div className="rounded border border-dashed border-border px-3 py-10 text-center text-sm text-muted-foreground">
            {i18nT("No actions match this search.")}
          </div>
        )}
      </div>
    </section>
  );
}
