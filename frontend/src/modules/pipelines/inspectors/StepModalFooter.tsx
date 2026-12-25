import { useState, type ReactNode } from "react";
import {
  IconDots,
  IconLoader2,
  IconPlayerPause,
  IconPlayerPlay,
  IconTrash,
} from "@tabler/icons-react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { IconAction } from "@/components/ui/icon-action";
import { LightweightTooltip } from "@/components/ui/lightweight-tooltip";
import { defineSourceText, useI18n } from "@/lib/i18n";

import {
  pipelineNodeToSpec,
  updateManagedPipelineDefinition,
  type ManagedPipelineDefinition,
  type ManagedPipelineNodeRead,
  type ManagedPipelineNodeTypeDefinition,
} from "../api";
import { InspectorFooter } from "./Inspector";
import { useFooterSaveActions } from "./inspectorFooterSaveContext";
import { missingRequiredConfig } from "./nodeContractModel";

export interface StepModalRun {
  onRun: () => void;
  /** A step-specific reason it cannot run yet, such as a missing account. */
  blockedReason?: string | null;
  label?: string;
}

/**
 * The one footer every pipeline step modal uses: step housekeeping (pause,
 * delete) sits in a menu on the left, the main action is always Run on the
 * right, and a Save button appears only while there is something to save.
 */
export function StepModalFooter({
  definition,
  node,
  onDefinitionUpdated,
  nodeTypeDefinition,
  onDeleteStep,
  deletingStep = false,
  busy = false,
  leading,
  trailing,
  run,
  onClose,
}: {
  definition?: ManagedPipelineDefinition;
  node?: ManagedPipelineNodeRead;
  onDefinitionUpdated?: (definition: ManagedPipelineDefinition) => void;
  /** Lets the footer hold Resume until the step's required settings exist. */
  nodeTypeDefinition?: ManagedPipelineNodeTypeDefinition | null;
  onDeleteStep?: () => void;
  deletingStep?: boolean;
  /** A save or run is in flight; housekeeping actions wait for it. */
  busy?: boolean;
  /** Secondary links shown after the menu, such as "Open full editor". */
  leading?: ReactNode;
  /** Extra actions shown before Run, such as "Cancel run". */
  trailing?: ReactNode;
  run?: StepModalRun;
  onClose: () => void;
}) {
  const { t: i18nT } = useI18n();
  const pendingSaves = useFooterSaveActions().filter(
    (save) => save.dirty || save.saving,
  );
  const anySaving = busy || pendingSaves.some((save) => save.saving);
  const toggle = useStepEnabledToggle(definition, node, onDefinitionUpdated);
  const unsaved = pendingSaves.length > 0;
  const needsSetup =
    node !== undefined &&
    missingRequiredConfig(node, nodeTypeDefinition?.executable_required_config)
      .length > 0;
  const paused = node !== undefined && !node.enabled;
  // First matching reason wins: setup, then pause, then the step's own
  // reason, then unsaved edits.
  const runBlocked =
    (
      [
        [needsSetup, i18nT("Finish setting up this step before running it.")],
        [paused, i18nT("This step is paused. Resume it from the menu to run it.")],
        [Boolean(run?.blockedReason), run?.blockedReason ?? ""],
        [unsaved, i18nT("Save your changes before running this step.")],
      ] as const
    ).find(([applies]) => applies)?.[1] ?? null;
  const toggleLabel = !paused
    ? i18nT("Pause this step")
    : needsSetup
      ? i18nT("Resume (finish setup first)")
      : i18nT("Resume this step");

  return (
    <InspectorFooter>
      {toggle || onDeleteStep ? (
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <IconAction
              label={i18nT("More step actions")}
              size="comfortable"
              disabled={anySaving || deletingStep || toggle?.saving}
            >
              <IconDots className="h-4 w-4" />
            </IconAction>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="start" side="top">
            {toggle ? (
              <DropdownMenuItem
                disabled={unsaved || (paused && needsSetup)}
                onSelect={() => void toggle.run()}
              >
                {paused ? (
                  <IconPlayerPlay className="h-4 w-4" />
                ) : (
                  <IconPlayerPause className="h-4 w-4" />
                )}
                {toggleLabel}
              </DropdownMenuItem>
            ) : null}
            {toggle && onDeleteStep ? <DropdownMenuSeparator /> : null}
            {onDeleteStep ? (
              <DropdownMenuItem variant="destructive" onSelect={onDeleteStep}>
                <IconTrash className="h-4 w-4" />
                {i18nT("Delete step")}
              </DropdownMenuItem>
            ) : null}
          </DropdownMenuContent>
        </DropdownMenu>
      ) : null}
      {deletingStep || toggle?.saving ? (
        <span className="inline-flex items-center gap-1.5 text-label text-muted-foreground">
          <IconLoader2 className="h-3.5 w-3.5 animate-spin" />
          {deletingStep ? i18nT("Deleting...") : i18nT("Saving...")}
        </span>
      ) : null}
      {leading}
      <span className="flex-1" />
      <Button variant="ghost" onClick={onClose} disabled={anySaving}>
        {i18nT("Close")}
      </Button>
      {trailing}
      {pendingSaves.map((save) => (
        <Button
          key={save.id}
          onClick={() => void save.save()}
          disabled={save.saving || !save.dirty || busy}
        >
          {save.saving ? (
            <IconLoader2 className="h-4 w-4 animate-spin" />
          ) : null}
          {save.saving ? i18nT("Saving...") : save.label}
        </Button>
      ))}
      {run ? (
        <LightweightTooltip label={runBlocked ?? i18nT("Run this step now")}>
          <Button
            onClick={run.onRun}
            disabled={Boolean(runBlocked) || anySaving || deletingStep}
          >
            <IconPlayerPlay className="h-4 w-4" />
            {run.label ?? i18nT("Run step")}
          </Button>
        </LightweightTooltip>
      ) : null}
    </InspectorFooter>
  );
}

function useStepEnabledToggle(
  definition: ManagedPipelineDefinition | undefined,
  node: ManagedPipelineNodeRead | undefined,
  onDefinitionUpdated:
    ((definition: ManagedPipelineDefinition) => void) | undefined,
): { run: () => Promise<void>; saving: boolean } | null {
  const { t: i18nT } = useI18n();
  const [saving, setSaving] = useState(false);
  if (!definition || !node || !onDefinitionUpdated) return null;
  return {
    saving,
    run: async () => {
      setSaving(true);
      try {
        const nodes = definition.nodes.map(pipelineNodeToSpec);
        const target = nodes.find(
          (candidate) => candidate.node_key === node.node_key,
        );
        if (!target) {
          throw new Error(defineSourceText("Pipeline step was not found"));
        }
        target.enabled = !node.enabled;
        const updated = await updateManagedPipelineDefinition(definition.id, {
          nodes,
        });
        onDefinitionUpdated(updated);
        toast.success(
          node.enabled ? i18nT("Step paused") : i18nT("Step resumed"),
        );
      } catch (error) {
        toast.error(
          error instanceof Error
            ? error.message
            : i18nT("Failed to update step"),
        );
      } finally {
        setSaving(false);
      }
    },
  };
}
