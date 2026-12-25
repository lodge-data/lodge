import { useMemo, useState } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { cn } from "@/lib/utils";
import { defineText, useI18n, type LocalizedText } from "@/lib/i18n";
import { useConfirm } from "@/providers/ConfirmProvider";

import {
  updateManagedPipelineDefinition,
  type ManagedPipelineDefinition,
  type ManagedPipelineTriggerRead,
} from "../api";
import {
  Inspector,
  InspectorBody,
  InspectorFooter,
  InspectorHeader,
  InspectorSection,
  InspectorSubtitle,
  InspectorTitle,
} from "../inspectors/Inspector";
import { triggerTargetKeys } from "../pipelineCanvas/triggerNodes";
import { SchedulePicker } from "./SchedulePicker";
import {
  describeOwnership,
  isConnectionOwned,
  presentStartCondition,
  START_KIND_ICONS,
  type StartConditionKind,
} from "./startConditionCopy";
import {
  configForDraft,
  draftError,
  draftFromTrigger,
  draftHasNoSteps,
  draftTriggerType,
  isUnsavedTrigger,
  specsWithDraft,
  type StartChoice,
  type StartConditionDraft,
} from "./startConditionDraft";
import { specsWithoutTrigger } from "./triggerSpecs";

const CHOICES: Array<{
  value: StartChoice;
  kind: StartConditionKind;
  label: LocalizedText;
  hint: LocalizedText;
}> = [
  {
    value: "manual",
    kind: "manual",
    label: defineText("Only when someone runs it"),
    hint: defineText("Nothing happens until a person clicks Run."),
  },
  {
    value: "schedule",
    kind: "schedule",
    label: defineText("On a schedule"),
    hint: defineText("Every few hours, every day, every Monday, and so on."),
  },
  {
    value: "webhook",
    kind: "outside_call",
    label: defineText("When an outside system sends data"),
    hint: defineText("Another tool calls a private link to start this pipeline."),
  },
];

/**
 * One modal for everything about one start condition: what starts it, when,
 * whether it is on, and which steps it kicks off. It also adds a new condition
 * and removes one.
 */
export function StartConditionModal({
  definition,
  trigger,
  connectorsById,
  onOpenChange,
  onDefinitionUpdated,
  onConfigureWebhook,
}: {
  definition: ManagedPipelineDefinition;
  trigger: ManagedPipelineTriggerRead;
  connectorsById: ReadonlyMap<string, { display_name: string }>;
  onOpenChange: (open: boolean) => void;
  onDefinitionUpdated: (definition: ManagedPipelineDefinition) => void;
  onConfigureWebhook: () => void;
}) {
  const { t: i18nT } = useI18n();
  const confirm = useConfirm();
  const baseline = useMemo(() => draftFromTrigger(trigger), [trigger]);
  const [draft, setDraft] = useState<StartConditionDraft>(baseline);
  // A save hands back a new trigger; start the draft over from it.
  const [draftBaseline, setDraftBaseline] = useState(baseline);
  if (draftBaseline !== baseline) {
    setDraftBaseline(baseline);
    setDraft(baseline);
  }
  const [saving, setSaving] = useState(false);
  const unsaved = isUnsavedTrigger(trigger);

  const owned = isConnectionOwned(trigger);
  const draftType = draftTriggerType(trigger, draft);
  const preview = {
    trigger_type: draftType,
    config: configForDraft(trigger, draftType, draft),
    enabled: draft.enabled,
  };
  const { description, state, connectorName } = presentStartCondition(
    preview,
    connectorsById,
    definition.triggers_enabled,
    i18nT,
  );
  const error = draftError(trigger, draft);
  const dirty = unsaved || JSON.stringify(draft) !== JSON.stringify(baseline);
  const chosenSteps =
    draft.startNodeKeys ?? savedStartSteps(definition, trigger);
  const targets = chosenSteps.map(
    (key) =>
      definition.nodes.find((node) => node.node_key === key)?.display_name ||
      key,
  );

  function toggleStep(key: string, checked: boolean) {
    setDraft({
      ...draft,
      startNodeKeys: checked
        ? [...chosenSteps.filter((value) => value !== key), key]
        : chosenSteps.filter((value) => value !== key),
    });
  }

  async function remove() {
    const ok = await confirm({
      title: defineText("Remove start condition"),
      description:
        trigger.trigger_type === "webhook"
          ? defineText(
              "The pipeline will no longer start this way. The private link stops working and its secret is deleted. Past runs are kept.",
            )
          : defineText(
              "The pipeline will no longer start this way. Past runs are kept.",
            ),
      confirmLabel: defineText("Remove"),
      variant: "destructive",
    });
    if (!ok) return;
    setSaving(true);
    try {
      const updated = await updateManagedPipelineDefinition(definition.id, {
        triggers: specsWithoutTrigger(definition.triggers, trigger.trigger_key),
      });
      onDefinitionUpdated(updated);
      onOpenChange(false);
      toast.success(i18nT("Start condition removed"));
    } catch (exc) {
      toast.error(
        exc instanceof Error
          ? exc.message
          : i18nT("Failed to remove start condition"),
      );
    } finally {
      setSaving(false);
    }
  }

  async function save() {
    if (error) {
      toast.error(i18nT(error));
      return;
    }
    setSaving(true);
    try {
      const updated = await updateManagedPipelineDefinition(definition.id, {
        // A blank name is stored as the untranslated description so the
        // record reads the same in every locale.
        triggers: specsWithDraft(
          definition.triggers,
          trigger,
          draft,
          presentStartCondition(preview, connectorsById, true).description,
        ),
      });
      onDefinitionUpdated(updated);
      toast.success(i18nT("Start condition saved"));
    } catch (exc) {
      toast.error(
        exc instanceof Error
          ? exc.message
          : i18nT("Failed to save start condition"),
      );
    } finally {
      setSaving(false);
    }
  }

  return (
    <Inspector open onOpenChange={onOpenChange} size="form">
      <InspectorHeader>
        <div className="min-w-0 flex-1">
          <InspectorTitle>{description}</InspectorTitle>
          <InspectorSubtitle>
            {i18nT("Starts {steps}", {
              steps:
                targets.length > 0
                  ? targets.join(", ")
                  : i18nT("no steps yet"),
            })}
          </InspectorSubtitle>
        </div>
      </InspectorHeader>
      <InspectorBody>
        <label className="flex items-start justify-between gap-4 rounded-md border border-border px-3 py-2.5">
          <span className="min-w-0">
            <span className="block font-medium">
              {i18nT("Turned on")}
            </span>
            <span className="block text-label text-muted-foreground">
              {state === "paused"
                ? i18nT(
                    "On, but automatic starts are paused for this whole pipeline. Resume them from the toolbar.",
                  )
                : draft.enabled
                  ? i18nT("This will start the pipeline.")
                  : i18nT("Kept for later. It will not start anything.")}
            </span>
          </span>
          <input
            type="checkbox"
            role="switch"
            checked={draft.enabled}
            onChange={(event) =>
              setDraft({ ...draft, enabled: event.target.checked })
            }
            className="mt-1 h-4 w-4 shrink-0 accent-primary"
          />
        </label>

        <InspectorSection label={i18nT("What starts it")}>
          {owned ? (
            <p className="text-label text-muted-foreground">
              {describeOwnership(connectorName, i18nT)}
            </p>
          ) : (
            <div role="radiogroup" className="space-y-1.5">
              {CHOICES.map((choice) => {
                const Icon = START_KIND_ICONS[choice.kind];
                const checked = draft.choice === choice.value;
                return (
                  <label
                    key={choice.value}
                    className={cn(
                      "flex w-full cursor-pointer items-start gap-3 rounded-md border px-3 py-2.5 transition-colors has-[:focus-visible]:ring-2 has-[:focus-visible]:ring-ring",
                      checked
                        ? "selection-glass"
                        : "border-border hover:bg-muted/50",
                    )}
                  >
                    <input
                      type="radio"
                      name="start-choice"
                      checked={checked}
                      onChange={() => setDraft({ ...draft, choice: choice.value })}
                      className="sr-only"
                    />
                    <Icon
                      className={cn(
                        "mt-0.5 h-4 w-4 shrink-0",
                        checked ? "text-primary" : "text-muted-foreground",
                      )}
                      aria-hidden
                    />
                    <span className="min-w-0">
                      <span className="block font-medium">
                        {i18nT(choice.label)}
                      </span>
                      <span className="block text-label text-muted-foreground">
                        {i18nT(choice.hint)}
                      </span>
                    </span>
                  </label>
                );
              })}
            </div>
          )}
        </InspectorSection>

        {draftType === "interval" || draftType === "cron" ? (
          <InspectorSection label={i18nT("When")}>
            <SchedulePicker
              draft={draft.schedule}
              intervalOnly={owned}
              onChange={(schedule) => setDraft({ ...draft, schedule })}
            />
          </InspectorSection>
        ) : null}

        {draftType === "webhook" ? (
          <InspectorSection label={i18nT("Link for the outside system")}>
            <div className="flex items-center justify-between gap-3 rounded-md border border-border px-3 py-2.5 text-label">
              <span className="text-muted-foreground">
                {trigger.trigger_type === "webhook"
                  ? i18nT("Get the private link and secret, and send a test.")
                  : i18nT("Save first, then get the private link and secret.")}
              </span>
              <Button
                size="sm"
                variant="outline"
                disabled={trigger.trigger_type !== "webhook" || dirty}
                onClick={onConfigureWebhook}
              >
                {i18nT("Set up link")}
              </Button>
            </div>
          </InspectorSection>
        ) : null}

        <InspectorSection label={i18nT("Starts these steps")}>
          {definition.nodes.length > 0 ? (
            <div className="max-h-56 space-y-0.5 overflow-y-auto rounded-md border border-border p-1">
              {definition.nodes.map((node) => (
                <label
                  key={node.node_key}
                  className="flex cursor-pointer items-center gap-2 rounded px-2 py-1.5 text-label hover:bg-muted/50"
                >
                  <input
                    type="checkbox"
                    checked={chosenSteps.includes(node.node_key)}
                    onChange={(event) =>
                      toggleStep(node.node_key, event.target.checked)
                    }
                    className="h-4 w-4 shrink-0 accent-primary"
                  />
                  <span className="min-w-0 truncate">
                    {node.display_name || node.node_key}
                  </span>
                </label>
              ))}
            </div>
          ) : (
            <p className="text-label text-muted-foreground">
              {i18nT("This pipeline has no steps yet. Add a step first.")}
            </p>
          )}
          <p className="text-caption text-muted-foreground">
            {i18nT(
              "Steps after the chosen ones run too. You can also drag from the Starts when block to a step on the canvas.",
            )}
          </p>
          {error && draftHasNoSteps(draft) ? (
            <p className="text-caption text-destructive">{i18nT(error)}</p>
          ) : null}
        </InspectorSection>

        <details className="text-label">
          <summary className="cursor-pointer select-none text-muted-foreground hover:text-foreground">
            {i18nT("Name")}
          </summary>
          <Input
            value={draft.name}
            onChange={(event) => setDraft({ ...draft, name: event.target.value })}
            placeholder={description}
            className="mt-2"
            aria-label={i18nT("Name")}
          />
        </details>
      </InspectorBody>
      <InspectorFooter>
        {!unsaved && !owned ? (
          <Button
            variant="ghost"
            className="text-destructive hover:bg-destructive/10 hover:text-destructive"
            onClick={() => void remove()}
            disabled={saving}
          >
            {i18nT("Remove start condition")}
          </Button>
        ) : null}
        <span className="flex-1" />
        <Button
          variant="ghost"
          onClick={() => onOpenChange(false)}
          disabled={saving}
        >
          {dirty ? i18nT("Cancel") : i18nT("Close")}
        </Button>
        {dirty ? (
          <Button onClick={() => void save()} disabled={saving}>
            {saving ? i18nT("Saving...") : i18nT("Save")}
          </Button>
        ) : null}
      </InspectorFooter>
    </Inspector>
  );
}

/** The steps the saved condition starts, as the canvas draws them. */
function savedStartSteps(
  definition: ManagedPipelineDefinition,
  trigger: ManagedPipelineTriggerRead,
): string[] {
  const byKey = new Map(definition.nodes.map((node) => [node.node_key, node]));
  const roots = definition.nodes
    .filter((node) => (node.dependencies ?? []).length === 0)
    .map((node) => node.node_key);
  return triggerTargetKeys(trigger, roots, byKey);
}
