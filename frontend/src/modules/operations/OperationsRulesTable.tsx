import { useCallback, useEffect, useState } from "react";
import { IconEdit, IconPlus } from "@tabler/icons-react";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { cn } from "@/lib/utils";
import type { EntityType } from "@/modules/admin/entityTypes/types";
import {
  entityTypeDisplayName,
  listRuleFirings,
  setRuleEnabled,
  triggerSummary,
  type ActionNameLookup,
  type OperationalRule,
  type OperationalRuleFiring,
} from "./operationalRulesApi";
import { defineSourceText, useI18n, getActiveLocale } from "@/lib/i18n";

/** What the project does on its own.
 *
 * Disarmed rules are listed alongside armed ones, because "why did nothing
 * happen" is answered by seeing a rule sitting there switched off. Firing
 * history includes refusals for the same reason: a rule that keeps declining
 * to propose is the most useful thing here, and it is invisible in a view
 * that only shows successes. */
export function OperationsRulesTable({
  rules,
  loading,
  error,
  onRuleChanged,
  onNewRule,
  onEditRule,
  selectedRuleId,
  actionNames = {},
  entityTypes = [],
}: {
  rules: OperationalRule[];
  loading: boolean;
  error: string | null;
  onRuleChanged: (rule: OperationalRule) => void;
  onNewRule: () => void;
  onEditRule: (rule: OperationalRule) => void;
  selectedRuleId?: string | null;
  /** Operation type id to display name, for naming an
   * ``operation_outcome`` trigger's watched action. */
  actionNames?: ActionNameLookup;
  /** The project's entity types, for showing an entity type's and a
   * property's display name instead of their raw schema keys. */
  entityTypes?: EntityType[];
}) {
  const { t: i18nT } = useI18n();
  const [expanded, setExpanded] = useState<string | null>(
    selectedRuleId ?? null,
  );
  useEffect(() => {
    if (selectedRuleId) setExpanded(selectedRuleId);
  }, [selectedRuleId]);

  if (loading) {
    return (
      <section className="flex min-h-0 flex-1 flex-col gap-2 bg-background p-4">
        {[0, 1, 2].map((row) => (
          <Skeleton key={row} className="h-14 w-full" />
        ))}
      </section>
    );
  }

  if (error) {
    return (
      <section className="flex min-h-0 flex-1 flex-col items-center justify-center bg-background p-6">
        <p className="text-sm text-destructive">{error}</p>
      </section>
    );
  }

  if (rules.length === 0) {
    return (
      <section className="flex min-h-0 flex-1 items-center justify-center bg-background p-6">
        <div className="max-w-md text-center">
          <h3 className="text-base font-semibold">
            {i18nT("No automations yet")}
          </h3>
          <p className="mt-1 text-xs text-muted-foreground">
            {i18nT(
              "An automation runs an action for one object at a time, so one object waiting on approval never blocks another.",
            )}
          </p>
          <Button className="mt-4" size="sm" onClick={onNewRule}>
            <IconPlus className="h-4 w-4" />
            {i18nT("New automation")}
          </Button>
        </div>
      </section>
    );
  }

  return (
    <section className="flex min-h-0 flex-1 flex-col overflow-auto bg-background">
      <header className="flex h-10 shrink-0 items-center gap-2 border-b border-border px-3">
        <span className="text-xs font-medium">{i18nT("Automations")}</span>
        <Button className="ml-auto h-7" size="sm" onClick={onNewRule}>
          <IconPlus className="h-3.5 w-3.5" />
          {i18nT("New automation")}
        </Button>
      </header>
      <ul className="divide-y divide-border">
        {rules.map((rule) => (
          <RuleRow
            key={rule.id}
            rule={rule}
            expanded={expanded === rule.id}
            onToggleExpanded={() =>
              setExpanded(expanded === rule.id ? null : rule.id)
            }
            onRuleChanged={onRuleChanged}
            onEdit={() => onEditRule(rule)}
            actionNames={actionNames}
            entityTypes={entityTypes}
          />
        ))}
      </ul>
    </section>
  );
}

function RuleRow({
  rule,
  expanded,
  onToggleExpanded,
  onRuleChanged,
  onEdit,
  actionNames,
  entityTypes,
}: {
  rule: OperationalRule;
  expanded: boolean;
  onToggleExpanded: () => void;
  onRuleChanged: (rule: OperationalRule) => void;
  onEdit: () => void;
  actionNames: ActionNameLookup;
  entityTypes: EntityType[];
}) {
  const { t: i18nT } = useI18n();
  const [pending, setPending] = useState(false);
  const [armError, setArmError] = useState<string | null>(null);

  const toggle = useCallback(async () => {
    setPending(true);
    setArmError(null);
    try {
      onRuleChanged(await setRuleEnabled(rule.id, !rule.enabled));
    } catch (err) {
      setArmError(
        err instanceof Error
          ? err.message
          : defineSourceText("Could not change this rule"),
      );
    } finally {
      setPending(false);
    }
  }, [onRuleChanged, rule.enabled, rule.id]);

  return (
    <li className="px-4 py-3">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <button
          type="button"
          onClick={onToggleExpanded}
          aria-expanded={expanded}
          className="min-w-0 flex-1 text-left"
        >
          <div className="flex items-center gap-2">
            <span
              aria-hidden
              className={cn(
                "h-2 w-2 shrink-0 rounded-full",
                rule.enabled ? "bg-emerald-500" : "bg-muted-foreground/40",
              )}
            />
            <span className="truncate text-sm font-medium">{rule.name}</span>
            <span className="shrink-0 text-caption text-muted-foreground">
              {rule.enabled ? i18nT("Armed") : i18nT("Off")}
            </span>
          </div>
          <p className="mt-0.5 truncate text-xs text-muted-foreground">
            {i18nT("{value0} · {value1}", {
              value0: triggerSummary(rule, actionNames, entityTypes),
              value1: entityTypeDisplayName(entityTypes, rule.entity_type),
            })}
          </p>
        </button>
        <Button
          size="icon"
          variant="ghost"
          className="h-7 w-7"
          aria-label={i18nT("Edit automation")}
          onClick={onEdit}
        >
          <IconEdit className="h-3.5 w-3.5" />
        </Button>
        <Button
          size="sm"
          variant={rule.enabled ? "outline" : "default"}
          onClick={toggle}
          disabled={pending}
        >
          {pending
            ? i18nT("Saving...")
            : rule.enabled
              ? i18nT("Disarm")
              : i18nT("Arm")}
        </Button>
      </div>
      {armError ? (
        <p className="mt-1 text-xs text-destructive">{armError}</p>
      ) : null}
      {expanded ? <RuleFirings ruleId={rule.id} /> : null}
    </li>
  );
}

function RuleFirings({ ruleId }: { ruleId: string }) {
  const { t: i18nT } = useI18n();
  const [firings, setFirings] = useState<OperationalRuleFiring[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    listRuleFirings(ruleId, 25, controller.signal)
      .then(setFirings)
      .catch((err: unknown) => {
        if (controller.signal.aborted) return;
        setError(
          err instanceof Error
            ? err.message
            : defineSourceText("Could not load firing history"),
        );
      });
    return () => controller.abort();
  }, [ruleId]);

  if (error) return <p className="mt-2 text-xs text-destructive">{error}</p>;
  if (!firings) return <Skeleton className="mt-2 h-16 w-full" />;
  if (firings.length === 0) {
    return (
      <p className="mt-2 text-xs text-muted-foreground">
        {i18nT("This rule has not fired yet.")}
      </p>
    );
  }

  return (
    <ul className="mt-2 space-y-1 rounded-md border border-border bg-muted/30 p-2">
      {firings.map((firing) => (
        <li
          key={firing.id}
          className="flex flex-wrap items-baseline gap-2 text-caption"
        >
          <span
            className={cn(
              "font-medium",
              firing.status === "succeeded" &&
                "text-emerald-600 dark:text-emerald-400",
              firing.status === "skipped" &&
                "text-amber-600 dark:text-amber-400",
              firing.status === "failed" && "text-destructive",
            )}
          >
            {firing.status}
          </span>
          <span className="text-muted-foreground">
            {firing.created_at
              ? new Date(firing.created_at).toLocaleString(getActiveLocale())
              : "-"}
          </span>
          {/* The reason it declined is the point of showing skipped firings. */}
          {firing.error ? (
            <span className="min-w-0 flex-1 truncate text-muted-foreground">
              {firing.error}
            </span>
          ) : null}
        </li>
      ))}
    </ul>
  );
}
