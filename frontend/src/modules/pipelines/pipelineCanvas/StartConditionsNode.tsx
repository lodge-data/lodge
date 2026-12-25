import { Handle, Position } from "@xyflow/react";

import { cn } from "@/lib/utils";
import { defineText, useI18n } from "@/lib/i18n";

import {
  presentStartCondition,
  type StartConditionState,
} from "../startConditions/startConditionCopy";
import type { PipelineNodeData } from "./types";

const STATE_LABELS = {
  on: defineText("On"),
  off: defineText("Off"),
  paused: defineText("Paused"),
} satisfies Record<StartConditionState, ReturnType<typeof defineText>>;

const STATE_CLASSES: Record<StartConditionState, string> = {
  on: "text-emerald-700 dark:text-emerald-300",
  off: "text-muted-foreground",
  paused: "text-amber-700 dark:text-amber-300",
};

export function StartConditionsNode({ data }: { data: PipelineNodeData }) {
  const { t } = useI18n();
  const condition = data.trigger;
  if (!condition) return null;
  const triggersEnabled = data.triggersEnabled ?? true;
  const { Icon, description, state } = presentStartCondition(
    condition,
    data.connectorsById,
    triggersEnabled,
    t,
  );
  const stateLabel = t(STATE_LABELS[state]);
  return (
    <section
      className="w-80 border border-border border-l-2 border-l-primary bg-background text-foreground"
      aria-label={t("Starts when")}
      data-testid="pipeline-trigger-node"
    >
      <div className="flex h-[38px] items-center justify-between gap-2 border-b px-3 text-xs">
        <span className="font-semibold">{t("Starts when")}</span>
        {!triggersEnabled ? (
          <span className="text-amber-700 dark:text-amber-300">
            {t("Automatic starts paused")}
          </span>
        ) : null}
      </div>
      <button
        type="button"
        className="nodrag flex h-[42px] w-full items-center gap-2.5 px-3 text-left text-sm hover:bg-muted focus-visible:outline focus-visible:outline-ring"
        data-trigger-key={condition.trigger_key}
        title={description}
        aria-label={`${description}, ${stateLabel}`}
        onClick={() => data.onSelectTrigger?.(condition)}
      >
        <Icon
          className={cn(
            "h-4 w-4 shrink-0",
            state === "on" ? "text-primary" : "text-muted-foreground",
          )}
          aria-hidden
        />
        <span
          className={cn(
            "min-w-0 flex-1 truncate",
            state !== "on" && "text-muted-foreground",
          )}
        >
          {description}
        </span>
        <span className={cn("shrink-0 text-xs", STATE_CLASSES[state])}>
          {stateLabel}
        </span>
      </button>
      <Handle type="source" position={Position.Right} />
    </section>
  );
}
