import { useEffect, useMemo, useState } from "react";
import { toast } from "sonner";
import { IconExternalLink } from "@tabler/icons-react";
import { Link } from "react-router-dom";

import { useTheme } from "@/providers/ThemeProvider";
import {
  fetchProjectDataTables,
  fetchTransform,
  fetchTransformOperationSpecs,
  updateTransformSource,
  type ProjectDataTableSummary,
  type TransformOperationSpec,
  type TransformSummary,
} from "@/modules/transforms/api";

import {
  bindPipelineNodeTransform,
  createPipelineNodeTransform,
  type ManagedPipelineDefinition,
  type ManagedPipelineGraphNode,
  type ManagedPipelineNodeRead,
  type ManagedPipelineNodeTypeDefinition,
  type ManagedPipelineRunNodeRead,
} from "../api";
import { Inspector, InspectorBody } from "./Inspector";
import { NodeContractPanel } from "./NodeContractPanel";
import { TransformInspectorConfiguredSections } from "./TransformInspectorConfiguredSections";
import { TransformInspectorConfigureSection } from "./TransformInspectorConfigureSection";
import { FooterSave } from "./inspectorFooterSaves";
import { StepModalFooter } from "./StepModalFooter";
import { TransformInspectorHeader } from "./TransformInspectorHeader";
import {
  pipelineRuntimeInputs,
  transformMatchesShell,
  transformRuntimeLogo,
  transformTypeLabel,
  uniqueTransformDisplayName,
} from "./transformInspectorHelpers";
import { NodeInputsSections } from "./NodeInputsSections";
import { StepOutputFolderSection } from "./StepOutputFolderSection";
import { defineSourceText, useI18n } from "@/lib/i18n";

interface Props {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  projectId: string;
  definition: ManagedPipelineDefinition;
  node: ManagedPipelineNodeRead;
  availableTransforms: TransformSummary[];
  graphNode?: ManagedPipelineGraphNode | null;
  graphNodesByKey: Map<string, ManagedPipelineGraphNode>;
  nodeTypeDefinition?: ManagedPipelineNodeTypeDefinition | null;
  onTransformCreated?: (transform: TransformSummary) => void;
  /** Pipeline definition node carrying ``config.transform_id``. */
  nodeConfig: Record<string, unknown>;
  /** Optional run node for last-run metrics in the header. */
  runNode?: ManagedPipelineRunNodeRead | null;
  displayName: string;
  onDefinitionUpdated: (definition: ManagedPipelineDefinition) => void;
  onDeleteStep: () => void;
  deletingStep: boolean;
  onRunStep: () => void;
}

export function TransformInspector({
  open,
  onOpenChange,
  projectId,
  definition,
  node,
  availableTransforms,
  graphNode,
  graphNodesByKey,
  nodeTypeDefinition,
  onTransformCreated,
  nodeConfig,
  runNode,
  displayName,
  onDefinitionUpdated,
  onDeleteStep,
  deletingStep,
  onRunStep,
}: Props) {
  const { t: i18nT } = useI18n();
  const { resolved: colorScheme } = useTheme();
  const transformId =
    typeof nodeConfig.transform_id === "string"
      ? nodeConfig.transform_id
      : null;
  const shellOperationKind =
    typeof nodeConfig.operation_kind === "string"
      ? nodeConfig.operation_kind
      : null;
  const shellTransformKind =
    typeof nodeConfig.transform_kind === "string"
      ? nodeConfig.transform_kind
      : null;
  const projectTransforms = useMemo(
    () =>
      availableTransforms.filter(
        (candidate) =>
          candidate.project_id === projectId && candidate.archived_at === null,
      ),
    [availableTransforms, projectId],
  );
  const [transform, setTransform] = useState<TransformSummary | null>(null);
  const [source, setSource] = useState<string>("");
  const [saving, setSaving] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [operationSpecs, setOperationSpecs] = useState<
    TransformOperationSpec[]
  >([]);
  const [outputTable, setOutputTable] =
    useState<ProjectDataTableSummary | null>(null);
  const [transformDraftId, setTransformDraftId] = useState("");
  const [creatingCodeTransform, setCreatingCodeTransform] = useState(false);
  const runtimeInputs = useMemo(
    () => pipelineRuntimeInputs(definition, node, graphNode, transform),
    [definition, graphNode, node, transform],
  );

  useEffect(() => {
    if (!open || !transformId) return;
    let cancelled = false;
    fetchTransform(transformId)
      .then((data) => {
        if (cancelled) return;
        setTransform(data);
        setSource(data.source_code);
        setLoadError(null);
      })
      .catch((err) => {
        if (cancelled) return;
        setTransform(null);
        setLoadError(
          err instanceof Error ? err.message : defineSourceText("Failed to load transform"),
        );
      });
    return () => {
      cancelled = true;
    };
  }, [open, transformId]);

  useEffect(() => {
    if (!open || operationSpecs.length > 0) return;
    const controller = new AbortController();
    fetchTransformOperationSpecs(controller.signal)
      .then(setOperationSpecs)
      .catch(() => {
        // operation_kind falls back to the raw slug via humanize(); a
        // missing spec list is purely cosmetic.
      });
    return () => controller.abort();
  }, [open, operationSpecs.length]);

  useEffect(() => {
    if (!open || !transform || transform.output_asset_kind !== "datatable")
      return;
    let cancelled = false;
    fetchProjectDataTables(projectId, { includeColumns: false })
      .then((rows) => {
        if (cancelled) return;
        const match =
          rows.find((row) => row.id === transform.output_asset_id) ?? null;
        setOutputTable(match);
      })
      .catch(() => {
        if (!cancelled) setOutputTable(null);
      });
    return () => {
      cancelled = true;
    };
  }, [open, transform, projectId]);

  const operationSpec = useMemo(
    () =>
      operationSpecs.find(
        (spec) =>
          spec.kind === (transform?.operation_kind ?? shellOperationKind),
      ) ?? null,
    [operationSpecs, shellOperationKind, transform],
  );
  const operationLabel = transformTypeLabel(
    transform?.kind ?? shellTransformKind,
    transform?.operation_kind ?? shellOperationKind,
    operationSpec?.label,
  );
  const HeaderLogo = transformRuntimeLogo(
    transform?.kind ?? shellTransformKind,
  );
  const operationDescription = operationSpec?.description ?? null;

  const sourceDirty = transform !== null && source !== transform.source_code;

  useEffect(() => {
    const matchingTransforms = shellOperationKind
      ? projectTransforms.filter((candidate) =>
          transformMatchesShell(
            candidate,
            shellOperationKind,
            shellTransformKind,
          ),
        )
      : projectTransforms;
    setTransformDraftId(transformId ?? matchingTransforms[0]?.id ?? "");
  }, [projectTransforms, shellOperationKind, shellTransformKind, transformId]);

  const handleSave = async () => {
    if (!transform) return;
    setSaving(true);
    try {
      await updateTransformSource(transform.id, source);
      toast.success(i18nT("Transform saved"));
      const refreshed = await fetchTransform(transform.id);
      setTransform(refreshed);
      setSource(refreshed.source_code);
    } catch (err) {
      toast.error(
        err instanceof Error ? err.message : i18nT("Failed to save transform"),
      );
    } finally {
      setSaving(false);
    }
  };

  const handleSaveTransformBinding = async () => {
    const selected = projectTransforms.find(
      (candidate) => candidate.id === transformDraftId,
    );
    if (!selected) {
      toast.error(i18nT("Select a transform first"));
      return;
    }
    if (selected.project_id !== projectId) {
      toast.error(i18nT("That transform belongs to a different project"));
      return;
    }
    if (shellOperationKind && selected.operation_kind !== shellOperationKind) {
      toast.error(
        i18nT("Select a {value0} transform", { value0: operationLabel }),
      );
      return;
    }
    if (shellTransformKind && selected.kind !== shellTransformKind) {
      toast.error(
        i18nT("Select a {value0} transform", { value0: operationLabel }),
      );
      return;
    }
    setSaving(true);
    try {
      const result = await bindPipelineNodeTransform(
        definition.id,
        node.node_key,
        {
          transform_id: selected.id,
        },
      );
      onDefinitionUpdated(result.definition);
      onTransformCreated?.(result.transform);
      setTransform(result.transform);
      setSource(result.transform.source_code);
      toast.success(i18nT("Transform copied into this node"));
    } catch (err) {
      toast.error(
        err instanceof Error
          ? err.message
          : i18nT("Failed to configure transform node"),
      );
    } finally {
      setSaving(false);
    }
  };

  const handleCreateCodeTransform = async () => {
    if (!shellTransformKind) return;
    setCreatingCodeTransform(true);
    try {
      const result = await createPipelineNodeTransform(
        definition.id,
        node.node_key,
        {
          transform: {
            project_id: projectId,
            display_name: uniqueTransformDisplayName(
              projectTransforms,
              `New ${operationLabel}`,
            ),
            description: i18nT("Created from pipeline node {name}.", {
              name: displayName,
            }),
            kind: shellTransformKind,
            operation_kind: shellOperationKind ?? "code",
            source_code: "",
            inputs: [],
            auto_rerun_on_upstream: false,
          },
        },
      );
      const created = result.transform;
      if (created.project_id !== projectId) {
        throw new Error(
          defineSourceText("The transform was created in a different project, so it cannot be used by this pipeline node."),
        );
      }
      onTransformCreated?.(created);
      onDefinitionUpdated(result.definition);
      setTransform(created);
      setSource(created.source_code);
      toast.success(
        i18nT("{value0} transform created", { value0: operationLabel }),
      );
    } catch (err) {
      toast.error(
        err instanceof Error
          ? err.message
          : i18nT("Failed to create {value0} transform", {
              value0: operationLabel,
            }),
      );
    } finally {
      setCreatingCodeTransform(false);
    }
  };

  return (
    <Inspector open={open} onOpenChange={onOpenChange}>
      <TransformInspectorHeader
        nodeTypeDefinition={nodeTypeDefinition}
        fallbackLogo={HeaderLogo}
        title={transform?.display_name ?? displayName}
        subtitle={
          transform
            ? defineSourceText("{value0} · {value1}", { value0: operationLabel, value1: transform.kind })
            : shellOperationKind
              ? defineSourceText("{value0} · not set up yet", { value0: operationLabel })
              : defineSourceText("Transform · not set up yet")
        }
      />

      <InspectorBody>
        <FooterSave
          id="transform-source"
          label={i18nT("Save code")}
          dirty={sourceDirty}
          saving={saving}
          save={handleSave}
        />
        {loadError && (
          <div className="rounded border border-red-300 bg-red-50 px-3 py-2 text-sm text-red-800">
            {loadError}
          </div>
        )}
        <NodeContractPanel
          node={node}
          definition={definition}
          graphNode={graphNode}
          graphNodesByKey={graphNodesByKey}
          nodeTypeDefinition={nodeTypeDefinition}
        />
        <NodeInputsSections
          definition={definition}
          node={node}
          nodeTypeDefinition={nodeTypeDefinition ?? null}
          onDefinitionUpdated={onDefinitionUpdated}
        />
        <StepOutputFolderSection
          definition={definition}
          node={node}
          onDefinitionUpdated={onDefinitionUpdated}
        />
        {!transformId && (
          <TransformInspectorConfigureSection
            operationLabel={operationLabel}
            projectTransforms={projectTransforms}
            shellOperationKind={shellOperationKind}
            shellTransformKind={shellTransformKind}
            transformDraftId={transformDraftId}
            saving={saving}
            creatingCodeTransform={creatingCodeTransform}
            onCreateCodeTransform={() => void handleCreateCodeTransform()}
            onTransformDraftChange={setTransformDraftId}
            onSaveTransformBinding={() => void handleSaveTransformBinding()}
          />
        )}
        {!transform && !loadError && transformId && (
          <div className="text-sm text-muted-foreground">
            {i18nT("Loading transform…")}
          </div>
        )}

        {transform && (
          <TransformInspectorConfiguredSections
            node={node}
            nodeConfig={nodeConfig}
            operationLabel={operationLabel}
            operationDescription={operationDescription}
            transform={transform}
            outputTable={outputTable}
            projectId={projectId}
            runNode={runNode}
            runtimeInputs={runtimeInputs}
            source={source}
            colorScheme={colorScheme}
            onSourceChange={setSource}
          />
        )}
      </InspectorBody>

      <StepModalFooter
        definition={definition}
        node={node}
        onDefinitionUpdated={onDefinitionUpdated}
        nodeTypeDefinition={nodeTypeDefinition}
        onDeleteStep={onDeleteStep}
        deletingStep={deletingStep}
        busy={saving}
        leading={
          transform ? (
            <Link
              to={`/projects/${projectId}/transforms/${transform.id}`}
              className="inline-flex items-center gap-1 text-label text-primary underline-offset-2 hover:underline"
            >
              {i18nT("Open full editor")}
              <IconExternalLink className="h-3 w-3" />
            </Link>
          ) : null
        }
        run={{
          onRun: onRunStep,
          blockedReason: transform
            ? null
            : i18nT("Choose or create a transform before running this step."),
        }}
        onClose={() => onOpenChange(false)}
      />
    </Inspector>
  );
}
