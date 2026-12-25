import { useEditorSession } from "@/hooks/useEditorSession";
import { useMemo, useState } from "react";
import { toast } from "sonner";


import {
  eligibleRunAfterNodes,
  runAfterKeysFromPipelineNode,
  setPipelineNodeRunAfterKeys,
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

export function RunOrderSection({
  definition,
  node,
  onDefinitionUpdated,
}: {
  definition: ManagedPipelineDefinition;
  node: ManagedPipelineNodeRead;
  onDefinitionUpdated: (definition: ManagedPipelineDefinition) => void;
}) {
  const { t: i18nT } = useI18n();
  const candidates = useMemo(
    () => eligibleRunAfterNodes(definition, node),
    [definition, node],
  );
  const currentPrerequisites = useMemo(
    () => runAfterKeysFromPipelineNode(node),
    [node],
  );
  const currentSet = useMemo(
    () => new Set(currentPrerequisites),
    [currentPrerequisites],
  );
  const sortedCandidates = useMemo(
    () =>
      [...candidates].sort((left, right) => {
        const leftSelected = currentSet.has(left.node_key);
        const rightSelected = currentSet.has(right.node_key);
        if (leftSelected !== rightSelected) return leftSelected ? -1 : 1;
        return (left.display_name || left.node_key).localeCompare(
          right.display_name || right.node_key,
        );
      }),
    [candidates, currentSet],
  );
  const [draft, setDraft] = useState<string[]>(currentPrerequisites);
  const [saving, setSaving] = useState(false);

  useEditorSession(true, JSON.stringify([definition.id, node.node_key]), () => {
    setDraft(currentPrerequisites);
  });

  const dirty = !sameStringList(draft, currentPrerequisites);

  async function handleSave() {
    setSaving(true);
    try {
      const nodes = setPipelineNodeRunAfterKeys(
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
          ? i18nT(
              "{count, plural, one {Saved # run-order prerequisite} other {Saved # run-order prerequisites}}",
              { count: draft.length },
            )
          : i18nT("Cleared run-order prerequisites"),
      );
    } catch (err) {
      toast.error(
        err instanceof Error
          ? err.message
          : i18nT("Failed to update run order"),
      );
    } finally {
      setSaving(false);
    }
  }

  useRegisterFooterSave({
    id: "step-run-order",
    label: i18nT("Save run order"),
    dirty: dirty && sortedCandidates.length > 0,
    saving,
    save: handleSave,
  });

  if (definition.nodes.length <= 1) return null;

  return (
    <InspectorSection label={defineSourceText("Run order")}>
      <div className="space-y-2">
        <p className="text-xs text-muted-foreground">
          {i18nT("Steps that must finish first, even though this step does not read their data.")}
        </p>
        {sortedCandidates.length === 0 ? (
          <p className="text-xs italic text-muted-foreground">
            {i18nT(
              "No other step can run before this one without creating a cycle.",
            )}
          </p>
        ) : (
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
                      {currentSet.has(candidate.node_key)
                        ? i18nT(" · waits for this")
                        : ""}
                    </span>
                  </span>
                </label>
              );
            })}
          </div>
        )}
      </div>
    </InspectorSection>
  );
}

function sameStringList(left: string[], right: string[]): boolean {
  if (left.length !== right.length) return false;
  const rightSet = new Set(right);
  return left.every((value) => rightSet.has(value));
}
