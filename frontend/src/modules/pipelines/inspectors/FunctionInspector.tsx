import { NodeInputsSections } from "./NodeInputsSections";
import { IconCode, IconLoader2 } from "@tabler/icons-react";
import { useMemo, useState } from "react";
import { toast } from "sonner";

import type { ConnectorSchema, SchemaFormValue } from "@/api/types";
import { Button } from "@/components/ui/button";
import { SchemaForm } from "@/modules/admin/connectors/SchemaForm";

import {
  updateManagedPipelineDefinition,
  reviewFunctionPackageRequest,
  pipelineNodeToSpec,
  type ManagedPipelineDefinition,
  type ManagedPipelineGraphNode,
  type ManagedPipelineNodeRead,
  type ManagedPipelineNodeTypeDefinition,
  type ManagedPipelineRunNodeRead,
  type FunctionRead,
} from "../api";
import {
  PipelineOutputPreviewDialog as TestOutputPreviewDialog,
  PipelineOutputPreviewList as TestOutputList,
} from "../PipelineOutputPreviewDialog";
import { previewablePipelineOutputs as previewableTestOutputs } from "../pipelineOutputPreviews";
import {
  Inspector,
  InspectorBody,
  InspectorFact,
  InspectorHeader,
  InspectorSection,
  InspectorStatusPill,
  InspectorSubtitle,
  InspectorTitle,
} from "./Inspector";
import { StepModalFooter } from "./StepModalFooter";
import { StepOutputFolderSection } from "./StepOutputFolderSection";
import { NodeContractPanel } from "./NodeContractPanel";
import { PurgeNodeOutputsButton } from "./PurgeNodeOutputsButton";
import { RunNodeActivityDetails } from "./RunNodeActivityDetails";
import { RunNodeFailureDetails } from "./RunNodeFailureDetails";
import { defineSourceText, useI18n } from "@/lib/i18n";

export function FunctionInspector({
  open,
  onOpenChange,
  definition,
  node,
  functionAsset,
  graphNode,
  graphNodesByKey,
  nodeTypeDefinition,
  runNode,
  onDefinitionUpdated,
  onDeleteStep,
  deletingStep,
  onRunStep,
  onOpenFunctionEditor,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  definition: ManagedPipelineDefinition;
  node: ManagedPipelineNodeRead;
  functionAsset: FunctionRead;
  graphNode: ManagedPipelineGraphNode | null;
  graphNodesByKey: Map<string, ManagedPipelineGraphNode>;
  nodeTypeDefinition: ManagedPipelineNodeTypeDefinition | null;
  runNode: ManagedPipelineRunNodeRead | null;
  onDefinitionUpdated: (definition: ManagedPipelineDefinition) => void;
  onDeleteStep: () => void;
  deletingStep: boolean;
  onRunStep: () => void;
  onOpenFunctionEditor?: (
    functionAsset: FunctionRead,
    node: ManagedPipelineNodeRead,
  ) => void;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const settingsSchema = useMemo(
    () => functionSettingsSchema(functionAsset.settings_schema),
    [functionAsset.settings_schema],
  );
  const [settingsDraft, setSettingsDraft] = useState<SchemaFormValue>(() =>
    recordValue(node.config?.settings),
  );
  const [savingSettings, setSavingSettings] = useState(false);
  const [packageDecisions, setPackageDecisions] = useState<
    Record<string, string>
  >({});
  const [reviewingPackage, setReviewingPackage] = useState<string | null>(null);

  const settingsDirty =
    JSON.stringify(settingsDraft) !==
    JSON.stringify(recordValue(node.config?.settings));
  const settingsCount = Object.keys(settingsSchema.properties ?? {}).length;
  const packageSummary =
    functionAsset.package_requirements.length > 0
      ? functionAsset.package_requirements.join(", ")
      : i18nT("Standard library");
  const reviewablePackages = (functionAsset.package_requests ?? []).filter(
    (request) =>
      (packageDecisions[request.id] ?? request.status) !== "approved",
  );
  const pendingPackages = reviewablePackages.filter(
    (request) =>
      (packageDecisions[request.id] ?? request.status) === "requested",
  );

  async function reviewPackage(
    requestId: string,
    status: "approved" | "denied",
  ) {
    setReviewingPackage(requestId);
    try {
      await reviewFunctionPackageRequest(requestId, status);
      setPackageDecisions((current) => ({ ...current, [requestId]: status }));
      toast.success(status === "approved" ? i18nT("Approved") : i18nT("Denied"));
    } catch (err) {
      toast.error(
        err instanceof Error ? err.message : i18nT("Something went wrong"),
      );
    } finally {
      setReviewingPackage(null);
    }
  }
  const previewableOutputs = useMemo(
    () =>
      previewableTestOutputs(
        runNode?.output_assets ?? [],
        definition.project_id,
        runNode?.run_id,
        runNode?.node_key,
      ),
    [
      definition.project_id,
      runNode?.node_key,
      runNode?.output_assets,
      runNode?.run_id,
    ],
  );
  const [selectedPreviewIndex, setSelectedPreviewIndex] = useState<
    number | null
  >(null);
  const selectedPreview =
    selectedPreviewIndex === null
      ? null
      : (previewableOutputs[selectedPreviewIndex] ?? null);

  async function saveSettings() {
    setSavingSettings(true);
    try {
      const nodeSpecs = definition.nodes.map(pipelineNodeToSpec);
      const target = nodeSpecs.find(
        (candidate) => candidate.node_key === node.node_key,
      );
      if (!target)
        throw new Error(defineSourceText("Pipeline node was not found"));
      target.config = {
        ...(target.config ?? {}),
        settings: settingsDraft,
      };
      const updated = await updateManagedPipelineDefinition(definition.id, {
        nodes: nodeSpecs,
      });
      onDefinitionUpdated(updated);
      toast.success(i18nT("Node settings saved"));
    } catch (err) {
      toast.error(
        err instanceof Error
          ? err.message
          : i18nT("Failed to save node settings"),
      );
    } finally {
      setSavingSettings(false);
    }
  }

  return (
    <Inspector open={open} onOpenChange={onOpenChange}>
      <InspectorHeader>
        <IconCode className="h-4 w-4" aria-hidden />
        <div className="min-w-0 flex-1">
          <InspectorTitle>
            {node.display_name || functionAsset.name}
          </InspectorTitle>
          <InspectorSubtitle>{i18nT("Generated function")}</InspectorSubtitle>
        </div>
      </InspectorHeader>
      <InspectorBody>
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
          nodeTypeDefinition={nodeTypeDefinition}
          onDefinitionUpdated={onDefinitionUpdated}
        />
        <InspectorSection label={defineSourceText("Source")}>
          <div className="rounded border border-border bg-muted/20 px-3 py-2">
            <Button
              type="button"
              size="sm"
              variant="outline"
              className="h-8"
              onClick={() => onOpenFunctionEditor?.(functionAsset, node)}
              disabled={!onOpenFunctionEditor}
            >
              <IconCode className="h-4 w-4" />
              {i18nRich("Open code")}
            </Button>
          </div>
        </InspectorSection>

        <StepOutputFolderSection
          definition={definition}
          node={node}
          onDefinitionUpdated={onDefinitionUpdated}
        />

        <InspectorSection label={defineSourceText("Settings")}>
          {settingsCount > 0 ? (
            <div className="space-y-2">
              <SchemaForm
                schema={settingsSchema}
                value={settingsDraft}
                onChange={setSettingsDraft}
                idPrefix={`function-${node.node_key}-settings`}
              />
              <Button
                type="button"
                size="sm"
                className="h-8"
                onClick={() => void saveSettings()}
                disabled={savingSettings || !settingsDirty}
              >
                {savingSettings ? (
                  <IconLoader2 className="h-4 w-4 animate-spin" />
                ) : null}{" "}
                {i18nT("{value0} Save settings", { value0: " " })}
              </Button>
            </div>
          ) : (
            <div className="rounded border border-dashed border-border bg-muted/20 p-3 text-xs text-muted-foreground">
              {i18nT("This generated node has no configurable settings.")}
            </div>
          )}
        </InspectorSection>

        <InspectorSection label={defineSourceText("Interface")}>
          <div className="space-y-2 rounded border border-border bg-muted/20 px-3 py-2">
            <InspectorFact
              label={defineSourceText("Reads")}
              value={
                functionAsset.input_schema.length
                  ? defineSourceText("{value0} input", {
                      value0: functionAsset.input_schema.length,
                    })
                  : defineSourceText("Upstream pipeline outputs")
              }
            />
            <InspectorFact
              label={defineSourceText("Creates")}
              value={
                functionAsset.output_schema.length
                  ? defineSourceText("{value0} output", {
                      value0: functionAsset.output_schema.length,
                    })
                  : defineSourceText("Declared by returned manifest")
              }
            />
            <InspectorFact
              label={defineSourceText("Packages")}
              value={packageSummary}
            />
            {pendingPackages.length > 0 ? (
              <InspectorFact
                label={defineSourceText("Access")}
                value={i18nT(
                  "{count, plural, one {# package request pending} other {# package requests pending}}",
                  { count: pendingPackages.length },
                )}
              />
            ) : null}
            {reviewablePackages.length > 0 ? (
              <div className="max-h-40 space-y-2 overflow-y-auto">
                {reviewablePackages.map((request) => (
                  <div
                    key={request.id}
                    className="flex items-center gap-2 text-xs"
                  >
                    <span className="min-w-0 flex-1 truncate">
                      {request.package_name}
                      {request.version_specifier ?? ""}
                    </span>
                    {(packageDecisions[request.id] ?? request.status) ===
                    "denied" ? (
                      <span>{i18nT("Denied")}</span>
                    ) : null}
                    <Button
                      size="sm"
                      variant="outline"
                      disabled={reviewingPackage !== null}
                      onClick={() => void reviewPackage(request.id, "approved")}
                    >
                      {i18nT("Approve")}
                    </Button>
                    {(packageDecisions[request.id] ?? request.status) ===
                    "requested" ? (
                      <Button
                        size="sm"
                        variant="ghost"
                        disabled={reviewingPackage !== null}
                        onClick={() => void reviewPackage(request.id, "denied")}
                      >
                        {i18nT("Deny")}
                      </Button>
                    ) : null}
                  </div>
                ))}
              </div>
            ) : null}
          </div>
        </InspectorSection>

        {runNode ? (
          <InspectorSection
            label={defineSourceText("Last run on this pipeline")}
          >
            <div className="rounded border border-border bg-muted/20 px-3 py-2 text-meta">
              <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
                <InspectorStatusPill status={runNode.status} />
                {i18nRich("<tag0> attempt {value0} </tag0>", {
                  value0: runNode.attempt_count,
                  tag0: (chunks) => (
                    <span className="text-muted-foreground">{chunks}</span>
                  ),
                })}
              </div>
              <RunNodeFailureDetails runNode={runNode} />
              {previewableOutputs.length > 0 ? (
                <TestOutputList
                  outputs={previewableOutputs}
                  onOpenPreview={setSelectedPreviewIndex}
                />
              ) : null}
              <RunNodeActivityDetails
                runNode={runNode}
                projectId={definition.project_id}
              />
            </div>
          </InspectorSection>
        ) : null}

        <InspectorSection label={defineSourceText("Maintenance")}>
          <PurgeNodeOutputsButton
            definitionId={node.definition_id}
            nodeKey={node.node_key}
          />
          <p className="mt-1 text-caption text-muted-foreground">
            {i18nT(
              "Delete every document, file, and table this step produced across all runs (including any left behind by a failed run).",
            )}
          </p>
        </InspectorSection>
      </InspectorBody>
      <StepModalFooter
        definition={definition}
        node={node}
        onDefinitionUpdated={onDefinitionUpdated}
        onDeleteStep={onDeleteStep}
        deletingStep={deletingStep}
        busy={savingSettings}
        run={{ onRun: onRunStep }}
        onClose={() => onOpenChange(false)}
      />
      <TestOutputPreviewDialog
        output={selectedPreview}
        open={selectedPreview !== null}
        onOpenChange={(nextOpen) => {
          if (!nextOpen) setSelectedPreviewIndex(null);
        }}
      />
    </Inspector>
  );
}

function functionSettingsSchema(
  schema: Record<string, unknown>,
): ConnectorSchema {
  const properties =
    schema.properties &&
    typeof schema.properties === "object" &&
    !Array.isArray(schema.properties)
      ? (schema.properties as ConnectorSchema["properties"])
      : {};
  const required = Array.isArray(schema.required)
    ? schema.required.filter((item): item is string => typeof item === "string")
    : [];
  return {
    type: "object",
    title: typeof schema.title === "string" ? schema.title : undefined,
    description:
      typeof schema.description === "string" ? schema.description : undefined,
    properties,
    required,
  };
}

function recordValue(value: unknown): SchemaFormValue {
  return value && typeof value === "object" && !Array.isArray(value)
    ? { ...(value as SchemaFormValue) }
    : {};
}
