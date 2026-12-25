import { useCallback } from "react";

import type { ManagedPipelineDefinition, ManagedPipelineRunRead } from "./api";
import { runTestScenarioName } from "./pipelineRunHistoryModel";
import { useI18n } from "@/lib/i18n";

/** Resolves a user id to the person's name, or null when unknown. */
export type PersonName = (userId: string) => string | null;

/** Plain-language answer to "what started this run". */
export function useRunTriggerLabel(
  definition: Pick<ManagedPipelineDefinition, "triggers">,
  personName: PersonName,
) {
  const { t: i18nT } = useI18n();
  return useCallback((run: ManagedPipelineRunRead): string => {
    const scenario = runTestScenarioName(run);
    if (scenario) return i18nT("Test: {value0}", { value0: scenario });
    const trigger = run.trigger_id
      ? definition.triggers.find((item) => item.id === run.trigger_id)
      : undefined;
    const triggerName = trigger?.display_name?.trim() || null;
    const person = run.actor_id ? personName(run.actor_id) : null;
    switch (run.trigger_reason) {
      case "manual":
        return person
          ? i18nT("Run by {value0}", { value0: person })
          : i18nT("Run manually");
      case "interval":
      case "cron":
        return triggerName
          ? i18nT("Schedule: {value0}", { value0: triggerName })
          : i18nT("Schedule");
      case "connector_completion":
        return i18nT("After a connection synced");
      case "connector_event":
        return i18nT("Connection event");
      case "upstream_materialization":
        return i18nT("Upstream data changed");
      case "webhook":
        return triggerName
          ? i18nT("Webhook: {value0}", { value0: triggerName })
          : i18nT("Webhook");
      case "stream":
        return i18nT("Live stream");
      case "backfill":
        return i18nT("Backfill");
      default:
        return triggerName ?? run.trigger_reason;
    }
  }, [definition, personName, i18nT]);
}
