// Turns a start condition into an editable draft and back into the trigger
// specs the definition update expects.

import { defineSourceText } from "@/lib/i18n";

import type {
  ManagedPipelineTriggerRead,
  ManagedPipelineTriggerSpec,
} from "../managedPipelineTypes";
import {
  DEFAULT_SCHEDULE,
  detectTimezone,
  normalizeStoredTimezone,
  parseCron,
  draftCron,
  intervalDraft,
  intervalMinutes,
  MAX_INTERVAL_MINUTES,
  MIN_INTERVAL_MINUTES,
  type ScheduleDraft,
} from "./scheduleModel";
import { isConnectionOwned } from "./startConditionCopy";
import { configForTriggerType, triggerToSpec } from "./triggerSpecs";

export type StartChoice = "manual" | "schedule" | "webhook";

export interface StartConditionDraft {
  name: string;
  enabled: boolean;
  choice: StartChoice;
  schedule: ScheduleDraft;
  /** The steps it starts, or null to keep the saved ones. */
  startNodeKeys: string[] | null;
}

export function draftHasNoSteps(draft: StartConditionDraft): boolean {
  return draft.startNodeKeys !== null && draft.startNodeKeys.length === 0;
}

/** A start condition opened from "Add start condition" and not saved yet. */
export function isUnsavedTrigger(trigger: ManagedPipelineTriggerRead): boolean {
  return trigger.id === "";
}

export function draftFromTrigger(
  trigger: ManagedPipelineTriggerRead,
): StartConditionDraft {
  const config = trigger.config ?? {};
  const cronText = typeof config.schedule === "string" ? config.schedule : "";
  const parsed = cronText ? parseCron(cronText) : null;
  const storedZone = typeof config.timezone === "string" ? config.timezone : "";
  return {
    name: trigger.display_name ?? "",
    enabled: trigger.enabled,
    choice:
      trigger.trigger_type === "manual"
        ? "manual"
        : trigger.trigger_type === "webhook"
          ? "webhook"
          : "schedule",
    schedule: {
      repeat:
        trigger.trigger_type === "cron"
          ? (parsed?.frequency ?? (cronText ? "custom" : "daily"))
          : "interval",
      ...intervalDraft(Number(config.interval_minutes) || 60),
      schedule: parsed ?? DEFAULT_SCHEDULE,
      cronText,
      timezone: storedZone
        ? normalizeStoredTimezone(storedZone)
        : detectTimezone(),
    },
    startNodeKeys: isUnsavedTrigger(trigger)
      ? Array.isArray(config.start_node_keys)
        ? config.start_node_keys.map(String)
        : []
      : null,
  };
}

export function draftTriggerType(
  trigger: ManagedPipelineTriggerRead,
  draft: StartConditionDraft,
): string {
  if (isConnectionOwned(trigger)) return trigger.trigger_type;
  if (draft.choice === "manual") return "manual";
  if (draft.choice === "webhook") return "webhook";
  return draft.schedule.repeat === "interval" ? "interval" : "cron";
}

/** A message for the first problem that blocks saving, or null. */
export function draftError(
  trigger: ManagedPipelineTriggerRead,
  draft: StartConditionDraft,
): string | null {
  // No steps would start the whole pipeline at run time.
  if (draftHasNoSteps(draft)) {
    return defineSourceText("Choose at least one step for it to start.");
  }
  const type = draftTriggerType(trigger, draft);
  if (type === "interval") {
    const minutes = intervalMinutes(draft.schedule);
    if (
      !Number.isInteger(minutes) ||
      minutes < MIN_INTERVAL_MINUTES ||
      minutes > MAX_INTERVAL_MINUTES
    ) {
      return defineSourceText(
        "Choose an interval between 5 minutes and 30 days.",
      );
    }
  }
  if (type === "cron" && !draftCron(draft.schedule)) {
    return defineSourceText("Enter a cron expression.");
  }
  return null;
}

/**
 * Every trigger of the definition as specs, with this one rewritten from the
 * draft, or added after the others when it is not saved yet. The next fire time is cleared whenever timing or the on/off switch
 * changed so the server computes it from the new settings.
 */
export function specsWithDraft(
  triggers: ManagedPipelineTriggerRead[],
  trigger: ManagedPipelineTriggerRead,
  draft: StartConditionDraft,
  fallbackName: string,
): ManagedPipelineTriggerSpec[] {
  const type = draftTriggerType(trigger, draft);
  const config = configForDraft(trigger, type, draft);
  const timingChanged =
    type !== trigger.trigger_type ||
    draft.enabled !== trigger.enabled ||
    config.interval_minutes !== trigger.config?.interval_minutes ||
    config.schedule !== trigger.config?.schedule ||
    config.timezone !== trigger.config?.timezone;
  const saved: ManagedPipelineTriggerSpec = {
    ...triggerToSpec(trigger),
    trigger_type: type,
    display_name: draft.name.trim() || fallbackName,
    enabled: draft.enabled,
    config,
    next_fire_at: timingChanged ? null : trigger.next_fire_at,
  };
  const specs = triggers.map((item) =>
    item.trigger_key === trigger.trigger_key ? saved : triggerToSpec(item),
  );
  return isUnsavedTrigger(trigger) ? [...specs, saved] : specs;
}

/** The config the trigger would save with, used for previews and saves. */
export function configForDraft(
  trigger: ManagedPipelineTriggerRead,
  type: string,
  draft: StartConditionDraft,
): Record<string, unknown> {
  const base: Record<string, unknown> =
    type === trigger.trigger_type
      ? { ...(trigger.config ?? {}) }
      : configForTriggerType(trigger, type);
  if (draft.startNodeKeys !== null) {
    delete base.target_node_keys;
    base.start_node_keys = [...new Set(draft.startNodeKeys)];
  }
  if (type === "interval") {
    return { ...base, interval_minutes: intervalMinutes(draft.schedule) };
  }
  if (type === "cron") {
    return {
      ...base,
      schedule: draftCron(draft.schedule),
      timezone: draft.schedule.timezone.trim() || "UTC",
    };
  }
  return base;
}
