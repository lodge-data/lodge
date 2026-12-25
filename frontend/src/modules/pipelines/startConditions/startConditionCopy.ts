// One plain-language description per start condition. The canvas block and
// the start-condition modal both read from here so they never disagree.

import {
  defineText,
  interpolateMessage,
  sourceText,
  type I18nContextValue,
} from "@/lib/i18n";

import {
  IconBolt,
  IconCalendarRepeat,
  IconHandClick,
  IconPlugConnected,
  IconWebhook,
} from "@tabler/icons-react";

import type { ManagedPipelineTriggerRead } from "../managedPipelineTypes";
import {
  TIMEZONE_OPTIONS,
  describeSchedule,
  normalizeStoredTimezone,
} from "./scheduleModel";

type Translate = I18nContextValue["t"];

const plainTranslate: Translate = (message, values) =>
  interpolateMessage(sourceText(message), values);

export type StartConditionKind =
  | "manual"
  | "schedule"
  | "new_data"
  | "outside_call"
  | "other";

export type StartConditionState = "on" | "off" | "paused";

export const START_KIND_ICONS: Record<StartConditionKind, typeof IconBolt> = {
  manual: IconHandClick,
  schedule: IconCalendarRepeat,
  new_data: IconPlugConnected,
  outside_call: IconWebhook,
  other: IconBolt,
};

/** Types a person can switch between; the rest are fixed by a connection. */
export const EDITABLE_START_TYPES = ["manual", "cron", "interval", "webhook"];

export function startConditionKind(
  trigger: Pick<ManagedPipelineTriggerRead, "trigger_type">,
): StartConditionKind {
  switch (trigger.trigger_type) {
    case "manual":
      return "manual";
    case "cron":
    case "interval":
      return "schedule";
    case "connector_completion":
    case "connector_event":
    case "stream":
      return "new_data";
    case "webhook":
      return "outside_call";
    default:
      return "other";
  }
}

/** True when the condition follows a connection and its type cannot change. */
export function isConnectionOwned(
  trigger: Pick<ManagedPipelineTriggerRead, "trigger_type">,
): boolean {
  return !EDITABLE_START_TYPES.includes(trigger.trigger_type);
}

export function connectorIdOf(
  trigger: Pick<ManagedPipelineTriggerRead, "config">,
): string | null {
  const value = String(trigger.config?.connector_id ?? "").trim();
  return value || null;
}

export function describeStartCondition(
  trigger: Pick<ManagedPipelineTriggerRead, "trigger_type" | "config">,
  connectorName: string | null,
  translate: Translate = plainTranslate,
): string {
  const connection = connectorName ?? translate(defineText("its connection"));
  const config = trigger.config ?? {};
  switch (trigger.trigger_type) {
    case "manual":
      return translate(defineText("When someone clicks Run"));
    case "cron":
      return withTimezone(
        describeSchedule(String(config.schedule ?? ""), translate),
        String(config.timezone ?? ""),
        translate,
      );
    case "interval":
      return describeInterval(Number(config.interval_minutes), translate);
    case "connector_completion":
      return translate(defineText("When {connection} gets new data"), {
        connection,
      });
    case "connector_event":
      return translate(defineText("When {connection} sends new events"), {
        connection,
      });
    case "stream":
      return translate(defineText("As {connection} streams new data"), {
        connection,
      });
    case "webhook":
      return translate(defineText("When an outside system sends data"));
    default:
      return translate(defineText("Custom start ({type})"), {
        type: trigger.trigger_type,
      });
  }
}

/** A clock time means nothing to a reader in another zone, so name its zone. */
function withTimezone(description: string, stored: string, translate: Translate): string {
  if (!stored.trim()) return description;
  const zone = normalizeStoredTimezone(stored);
  const option = TIMEZONE_OPTIONS.find((item) => item.value === zone);
  return `${description} · ${option ? translate(option.label) : zone}`;
}

export function describeInterval(
  minutes: number,
  translate: Translate = plainTranslate,
): string {
  if (!Number.isFinite(minutes) || minutes <= 0) {
    return translate(defineText("Repeats (interval not set)"));
  }
  if (minutes % 1440 === 0) {
    const days = minutes / 1440;
    return days === 1
      ? translate(defineText("Every day"))
      : translate(defineText("Every {count} days"), { count: days });
  }
  if (minutes % 60 === 0) {
    const hours = minutes / 60;
    return hours === 1
      ? translate(defineText("Every hour"))
      : translate(defineText("Every {count} hours"), { count: hours });
  }
  return translate(defineText("Every {count} minutes"), { count: minutes });
}

/**
 * Whether the condition will actually fire. A condition that is switched on
 * still does nothing while the pipeline's automatic starts are paused, and
 * a manual start is never affected by that pause.
 */
export function startConditionState(
  trigger: Pick<ManagedPipelineTriggerRead, "trigger_type" | "enabled">,
  triggersEnabled: boolean,
): StartConditionState {
  if (!trigger.enabled) return "off";
  if (!triggersEnabled && trigger.trigger_type !== "manual") return "paused";
  return "on";
}


/** Why a condition that follows a connection keeps its kind. */
export function describeOwnership(
  connectorName: string | null,
  translate: Translate = plainTranslate,
): string {
  const connection = connectorName ?? translate(defineText("the connection"));
  return translate(
    defineText(
      "This start follows {connection}, so its kind can't change. You can still turn it on or off here.",
    ),
    { connection },
  );
}

/** Everything the canvas row and the modal header show for one condition. */
export function presentStartCondition(
  trigger: Pick<
    ManagedPipelineTriggerRead,
    "trigger_type" | "config" | "enabled"
  >,
  connectorsById: ReadonlyMap<string, { display_name: string }> | undefined,
  triggersEnabled: boolean,
  translate: Translate = plainTranslate,
) {
  const connectorId = connectorIdOf(trigger);
  const connectorName = connectorId
    ? (connectorsById?.get(connectorId)?.display_name ?? null)
    : null;
  const kind = startConditionKind(trigger);
  return {
    kind,
    Icon: START_KIND_ICONS[kind],
    connectorName,
    description: describeStartCondition(trigger, connectorName, translate),
    state: startConditionState(trigger, triggersEnabled),
  };
}
