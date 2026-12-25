import { useEditorSession } from "@/hooks/useEditorSession";
/**
 * Reusable inspector section that lets an operator wire a downstream
 * step's input to the typed output of an upstream pipeline step.
 *
 * The section is rendered inside the existing inspector body for the
 * downstream consumer kinds such as ``transform_run`` and
 * ``datatable_materialization``.
 * Picking an upstream writes the data-source config and keeps that dependency
 * edge in sync. Additional run-after dependencies live in RunOrderSection.
 */

import { useMemo, useState } from "react";
import { toast } from "sonner";


import {
  eligibleUpstreamNodes,
  setPipelineNodeUpstreamKeys,
  upstreamKeysFromPipelineNode,
} from "../pipelineDefinitionMutations";
import {
  updateManagedPipelineDefinition,
  type ManagedPipelineDefinition,
  type ManagedPipelineNodeRead,
} from "../api";
import { nodeTypeLabel } from "../managedPipelineUi";
import { InspectorSection } from "./Inspector";
import { useRegisterFooterSave } from "./inspectorFooterSaveContext";
import { defineSourceText, useI18n } from "@/lib/i18n";

interface Props {
  definition: ManagedPipelineDefinition;
  node: ManagedPipelineNodeRead;
  onDefinitionUpdated: (definition: ManagedPipelineDefinition) => void;
}

const NONE = "__none__";

export function UpstreamLinkSection({
  definition,
  node,
  onDefinitionUpdated,
}: Props) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const candidates = useMemo(
    () => eligibleUpstreamNodes(definition, node),
    [definition, node],
  );
  const currentUpstreams = useMemo(
    () => upstreamKeysFromPipelineNode(node),
    [node],
  );
  const currentUpstreamSet = useMemo(
    () => new Set(currentUpstreams),
    [currentUpstreams],
  );
  const sortedCandidates = useMemo(
    () =>
      [...candidates].sort((left, right) => {
        const leftSelected = currentUpstreamSet.has(left.node_key);
        const rightSelected = currentUpstreamSet.has(right.node_key);
        if (leftSelected !== rightSelected) return leftSelected ? -1 : 1;
        return (left.display_name || left.node_key).localeCompare(
          right.display_name || right.node_key,
        );
      }),
    [candidates, currentUpstreamSet],
  );
  const supportsMultipleUpstreams =
    node.node_type === "connector_sync" || node.node_type === "transform_run";
  const [draft, setDraft] = useState<string[]>(currentUpstreams);
  const [saving, setSaving] = useState(false);

  useEditorSession(true, JSON.stringify([definition.id, node.node_key]), () => {
    setDraft(currentUpstreams);
  });

  const dirty = !sameStringList(draft, currentUpstreams);
  const noEligibleUpstreams = candidates.length === 0;

  const handleSave = async () => {
    setSaving(true);
    try {
      const nodes = setPipelineNodeUpstreamKeys(
        definition,
        node.node_key,
        draft,
      );
      const updated = await updateManagedPipelineDefinition(definition.id, {
        nodes,
      });
      onDefinitionUpdated(updated);
      toast.success(
        draft.length > 0
          ? i18nT("Wired {value0} from upstream", {
              value0: draft.length === 1 ? i18nT("input") : i18nT("inputs"),
            })
          : i18nT("Cleared upstream wiring"),
      );
    } catch (err) {
      toast.error(
        err instanceof Error
          ? err.message
          : i18nT("Failed to update upstream wiring"),
      );
    } finally {
      setSaving(false);
    }
  };

  useRegisterFooterSave({
    id: "step-inputs",
    label: i18nT("Save inputs"),
    dirty: dirty && !noEligibleUpstreams,
    saving,
    save: handleSave,
  });

  return (
    <InspectorSection label={defineSourceText("Inputs")}>
      <p className="text-xs text-muted-foreground">
        {i18nT("Choose which earlier steps this step reads data from.")}
      </p>
      {noEligibleUpstreams ? (
        <p className="text-xs italic text-muted-foreground">
          {i18nT(
            "Nothing feeds this step yet. Add an earlier step, then draw an arrow into this one.",
          )}
        </p>
      ) : supportsMultipleUpstreams ? (
        <div className="space-y-2">
          {sortedCandidates.map((candidate) => {
            const checked = draft.includes(candidate.node_key);
            return (
              <label
                key={candidate.node_key}
                className="flex items-start gap-2 rounded-md border border-border bg-background px-3 py-2 text-meta"
              >
                <input
                  type="checkbox"
                  checked={checked}
                  onChange={(event) =>
                    setDraft((current) =>
                      event.target.checked
                        ? current.includes(candidate.node_key)
                          ? current
                          : [...current, candidate.node_key]
                        : current.filter((key) => key !== candidate.node_key),
                    )
                  }
                  disabled={saving}
                  className="mt-0.5 h-4 w-4 accent-primary"
                />
                <span className="min-w-0">
                  <span className="block truncate font-medium">
                    {candidate.display_name || candidate.node_key}
                  </span>
                  <span className="block truncate text-xs text-muted-foreground">
                    {nodeTypeLabel(candidate.node_type)}
                    {currentUpstreamSet.has(candidate.node_key)
                      ? i18nT(" · connected")
                      : ""}
                  </span>
                </span>
              </label>
            );
          })}
        </div>
      ) : (
        <select
          className="border-input bg-background w-full rounded-md border px-3 py-2 text-sm"
          value={draft[0] ?? NONE}
          onChange={(event) =>
            setDraft(event.target.value === NONE ? [] : [event.target.value])
          }
          disabled={saving}
          aria-label={i18nT("Upstream pipeline step")}
        >
          <option value={NONE}>
            {i18nT("(none, pick a workspace asset instead)")}
          </option>
          {sortedCandidates.map((candidate) => (
            <option key={candidate.node_key} value={candidate.node_key}>
              {i18nRich("Output of {value0} ( {value1} )", {
                value0: candidate.display_name || candidate.node_key,
                value1: nodeTypeLabel(candidate.node_type),
              })}
            </option>
          ))}
        </select>
      )}
    </InspectorSection>
  );
}

function sameStringList(left: string[], right: string[]): boolean {
  if (left.length !== right.length) return false;
  const rightSet = new Set(right);
  return left.every((value) => rightSet.has(value));
}
