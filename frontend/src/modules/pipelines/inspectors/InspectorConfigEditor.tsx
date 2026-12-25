import { useEditorSession } from "@/hooks/useEditorSession";
import { useMemo, useState } from "react";
import { toast } from "sonner";

import {
  pipelineNodeToSpec,
  updateManagedPipelineDefinition,
  type ManagedPipelineDefinition,
  type ManagedPipelineNodeRead,
  type ManagedPipelineNodeTypeDefinition,
} from "../api";
import { InspectorSection } from "./Inspector";
import { useRegisterFooterSave } from "./inspectorFooterSaveContext";
import {
  editableConfigSchema,
  STEP_OUTPUT_FOLDER_KEY,
} from "./inspectorConfigFields";
import { InspectorConfigFields } from "./InspectorConfigForm";
import { PipelineStepContext } from "./pipelineStepContext";
import { defineSourceText, useI18n } from "@/lib/i18n";

/**
 * Schema-driven editor for a pipeline node's operator-facing config. The
 * editable fields are derived from the node type's `draft_config_schema` (its
 * declared interface), so any node — built-in or generated — becomes editable
 * the moment its definition declares scalar settings. Reference ids and
 * internal bookkeeping keys are excluded because they need pickers or are
 * runtime-managed; they survive the save untouched.
 */
export function InspectorConfigEditor({
  definition,
  node,
  nodeTypeDefinition,
  onDefinitionUpdated,
  title = defineSourceText("Settings"),
  emptyHint = defineSourceText("This step has no operator-editable settings."),
}: {
  definition: ManagedPipelineDefinition;
  node: ManagedPipelineNodeRead;
  nodeTypeDefinition: ManagedPipelineNodeTypeDefinition | null;
  onDefinitionUpdated: (definition: ManagedPipelineDefinition) => void;
  title?: string;
  emptyHint?: string;
}) {
  const { t: i18nT } = useI18n();
  const schema = useMemo(
    () => editableConfigSchema(nodeTypeDefinition?.draft_config_schema),
    [nodeTypeDefinition?.draft_config_schema],
  );

  const baseline = useMemo(() => recordValue(node.config), [node.config]);
  const stepContext = useMemo(
    () => ({ definition, nodeKey: node.node_key }),
    [definition, node.node_key],
  );
  const [draft, setDraft] = useState<Record<string, unknown>>(baseline);
  const [saving, setSaving] = useState(false);

  useEditorSession(true, JSON.stringify([definition.id, node.node_key]), () => {
    setDraft(recordValue(node.config));
  });

  const dirty = JSON.stringify(draft) !== JSON.stringify(baseline);

  useRegisterFooterSave({
    id: "step-settings",
    label: i18nT("Save settings"),
    dirty: Boolean(schema) && dirty,
    saving,
    save,
  });

  if (!schema) {
    return (
      <InspectorSection label={title}>
        <div className="rounded border border-dashed border-border bg-muted/20 p-3 text-xs text-muted-foreground">
          {emptyHint}
        </div>
      </InspectorSection>
    );
  }

  async function save() {
    setSaving(true);
    try {
      const nodeSpecs = definition.nodes.map(pipelineNodeToSpec);
      const target = nodeSpecs.find(
        (candidate) => candidate.node_key === node.node_key,
      );
      if (!target) throw new Error(defineSourceText("Pipeline step was not found"));
      // The step's folder has its own picker that saves on its own, so the
      // saved value wins over whatever this draft started from.
      target.config = withSavedStepFolder(draft, node.config);
      // Saving a config is the operator finishing configuration: activate
      // the step so Run works (the old dead end told them to enable a node
      // with no enable control anywhere).
      target.enabled = true;
      const updated = await updateManagedPipelineDefinition(definition.id, {
        nodes: nodeSpecs,
      });
      onDefinitionUpdated(updated);
      toast.success(i18nT("Step settings saved"));
    } catch (err) {
      toast.error(
        err instanceof Error
          ? err.message
          : i18nT("Failed to save step settings"),
      );
    } finally {
      setSaving(false);
    }
  }

  function setField(key: string, next: unknown) {
    setDraft((current) => {
      const updated = { ...current };
      if (next === undefined || next === "") {
        delete updated[key];
      } else {
        updated[key] = next;
      }
      return updated;
    });
  }

  return (
    <InspectorSection label={title}>
      <div className="space-y-4">
        <PipelineStepContext.Provider value={stepContext}>
          <InspectorConfigFields
            schema={schema}
            value={draft}
            onChange={setField}
            projectId={definition.project_id ?? undefined}
          />
        </PipelineStepContext.Provider>
      </div>
    </InspectorSection>
  );
}

/** A node config without the step folder, which this editor never owns. */
function recordValue(value: unknown): Record<string, unknown> {
  if (!value || typeof value !== "object" || Array.isArray(value)) return {};
  const rest = { ...(value as Record<string, unknown>) };
  delete rest[STEP_OUTPUT_FOLDER_KEY];
  return rest;
}

function withSavedStepFolder(
  draft: Record<string, unknown>,
  savedConfig: unknown,
): Record<string, unknown> {
  const saved =
    savedConfig && typeof savedConfig === "object" && !Array.isArray(savedConfig)
      ? (savedConfig as Record<string, unknown>)[STEP_OUTPUT_FOLDER_KEY]
      : undefined;
  return saved === undefined
    ? { ...draft }
    : { ...draft, [STEP_OUTPUT_FOLDER_KEY]: saved };
}
