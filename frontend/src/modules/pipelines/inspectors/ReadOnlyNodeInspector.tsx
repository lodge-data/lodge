import { useStepConnection } from "./useStepConnection";
import { IconCompass } from "@tabler/icons-react";
import { ConnectorWritebackReview } from "./ConnectorWritebackReview";
import type { ReactNode } from "react";


import {
  PIPELINE_DOWNSTREAM_CONSUMER_KINDS,
  type ManagedPipelineDefinition,
  type ManagedPipelineGraphNode,
  type ManagedPipelineNodeRead,
  type ManagedPipelineNodeTypeDefinition,
  type ManagedPipelineRunNodeRead,
} from "../api";
import { failedTally, processedTally } from "../pipelineRunUi";
import {
  Inspector,
  InspectorBody,
  InspectorHeader,
  InspectorKV,
  InspectorSectionLabel,
  InspectorSubtitle,
  InspectorTitle,
} from "./Inspector";
import { StepModalFooter } from "./StepModalFooter";
import {
  InspectorConfigEditor,
} from "./InspectorConfigEditor";
import {
  hasEditableConfig,
  STEP_OUTPUT_FOLDER_KEY,
  triggerBindingLabel,
  triggerBindingPath,
} from "./inspectorConfigFields";
import { StepOutputFolderSection } from "./StepOutputFolderSection";
import { APPLY_MAPPING_NODE_KEY } from "../pipelineDetailHelpers";
import { MapIntoOntologyLiveSection } from "./MapIntoOntologyLiveSection";
import { NodeContractPanel } from "./NodeContractPanel";
import { RunNodeActivityDetails } from "./RunNodeActivityDetails";
import { PurgeNodeOutputsButton } from "./PurgeNodeOutputsButton";
import { RunNodeFailureDetails } from "./RunNodeFailureDetails";
import { NodeInputsSections } from "./NodeInputsSections";
import { useI18n } from "@/lib/i18n";
import { isUuidLike } from "@/modules/workspace/assetKindLocatorBuild";

interface Props {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** Optional pipeline context that unlocks inline upstream wiring
   * for the downstream consumer kinds (e.g. datatable_materialization).
   * When any of these are omitted the inspector falls back to its
   * read-only behaviour. */
  definition?: ManagedPipelineDefinition;
  node?: ManagedPipelineNodeRead;
  onDefinitionUpdated?: (definition: ManagedPipelineDefinition) => void;
  graphNode?: ManagedPipelineGraphNode | null;
  graphNodesByKey?: Map<string, ManagedPipelineGraphNode>;
  nodeTypeDefinition?: ManagedPipelineNodeTypeDefinition | null;
  nodeConfig: Record<string, unknown>;
  runNode?: ManagedPipelineRunNodeRead | null;
  nodeKey: string;
  nodeType: string;
  displayName: string;
  onDeleteStep: () => void;
  deletingStep: boolean;
  onRunStep: () => void;
}

export function ReadOnlyNodeInspector({
  open,
  onOpenChange,
  definition,
  node,
  onDefinitionUpdated,
  graphNode,
  graphNodesByKey,
  nodeTypeDefinition,
  nodeConfig,
  runNode,
  nodeType,
  displayName,
  onDeleteStep,
  deletingStep,
  onRunStep,
}: Props) {
  const { t: i18nT } = useI18n();
  const consumerKinds = PIPELINE_DOWNSTREAM_CONSUMER_KINDS as readonly string[];
  // Map into ontology reads every upstream step's tables; a single-input picker
  // would replace its dependencies, so it shows what it mapped instead.
  const mapsIntoOntology = nodeTypeDefinition?.key === APPLY_MAPPING_NODE_KEY;
  const canWireUpstream =
    !mapsIntoOntology &&
    consumerKinds.includes(nodeType) &&
    definition !== undefined &&
    node !== undefined &&
    onDefinitionUpdated !== undefined;

  // The step's folder shows in its own "Saves to" section.
  const configRows = Object.entries(nodeConfig ?? {})
    .filter(([key]) => key !== STEP_OUTPUT_FOLDER_KEY)
    .map(([key, value]) => [
    humanizeNodeType(key),
    describeConfigValue(value, i18nT),
  ]) as Array<[string, ReactNode]>;

  const stepConnection = useStepConnection({
    definition,
    node,
    onDefinitionUpdated,
    onRunStep,
  });

  return (
      <Inspector open={open} onOpenChange={onOpenChange}>
        <InspectorHeader>
          <IconCompass className="h-4 w-4" aria-hidden />
          <div className="min-w-0 flex-1">
            <InspectorTitle>{displayName}</InspectorTitle>
            <InspectorSubtitle>
              {mapsIntoOntology
                ? nodeTypeDefinition!.description
                : humanizeNodeType(nodeType)}
            </InspectorSubtitle>
          </div>
        </InspectorHeader>
        <InspectorBody>
          {stepConnection.dialog}
          {node && (
            <NodeContractPanel
              node={node}
              definition={definition}
              graphNode={graphNode}
              graphNodesByKey={graphNodesByKey}
              nodeTypeDefinition={nodeTypeDefinition}
            />
          )}
          {stepConnection.control}
          {canWireUpstream && (
            <NodeInputsSections
              definition={definition!}
              node={node!}
              nodeTypeDefinition={nodeTypeDefinition ?? null}
              onDefinitionUpdated={onDefinitionUpdated!}
            />
          )}
          {mapsIntoOntology ? (
            <MapIntoOntologyLiveSection
              runNode={runNode}
              projectId={definition?.project_id}
            />
          ) : null}
          {definition && node && onDefinitionUpdated ? (
            <StepOutputFolderSection
              definition={definition}
              node={node}
              onDefinitionUpdated={onDefinitionUpdated}
            />
          ) : null}
          {definition &&
          node &&
          onDefinitionUpdated &&
          hasEditableConfig(nodeTypeDefinition) ? (
            <InspectorConfigEditor
              definition={definition}
              node={node}
              nodeTypeDefinition={nodeTypeDefinition ?? null}
              onDefinitionUpdated={onDefinitionUpdated}
              title={i18nT("Settings")}
            />
          ) : (
            <div>
              <InspectorSectionLabel>{i18nT("Settings")}</InspectorSectionLabel>
              <InspectorKV
                rows={
                  configRows.length > 0
                    ? configRows
                    : [[i18nT("Settings"), i18nT("None")]]
                }
              />
            </div>
          )}
          {runNode && nodeType === "connector_write" ? (
            <ConnectorWritebackReview
              runId={runNode.run_id}
              runNodeId={runNode.id}
            />
          ) : null}
          {runNode && (
            <div>
              <InspectorSectionLabel>
                {i18nT("Last run on this pipeline")}
              </InspectorSectionLabel>
              <div className="rounded border border-border bg-muted/20 px-3 py-2">
                <InspectorKV
                  rows={[
                    [i18nT("Status"), runNode.status],
                    [i18nT("Attempts"), String(runNode.attempt_count)],
                    [i18nT("Items processed"), String(processedTally(runNode))],
                    [i18nT("Errors"), String(failedTally(runNode))],
                  ]}
                />
                <RunNodeFailureDetails runNode={runNode} />
                <RunNodeActivityDetails
                  runNode={runNode}
                  projectId={definition?.project_id}
                />
                {runNode.output_assets.length > 0 && (
                  <PurgeNodeOutputsButton
                    definitionId={runNode.definition_id}
                    nodeKey={runNode.node_key}
                    className="mt-2 border-t border-border pt-2"
                  />
                )}
              </div>
            </div>
          )}
        </InspectorBody>
        <StepModalFooter
          definition={definition}
          node={node}
          onDefinitionUpdated={onDefinitionUpdated}
          nodeTypeDefinition={nodeTypeDefinition}
          onDeleteStep={onDeleteStep}
          deletingStep={deletingStep}
          run={{ onRun: stepConnection.run }}
          onClose={() => onOpenChange(false)}
        />
      </Inspector>
  );
}

/** A saved setting in words: never raw JSON or a bare id. */
function describeConfigValue(
  value: unknown,
  i18nT: ReturnType<typeof useI18n>["t"],
): string {
  const bound = triggerBindingPath(value);
  if (bound !== null) return triggerBindingLabel(bound, i18nT);
  if (value === null || value === undefined || value === "") return i18nT("None");
  if (typeof value === "boolean") return value ? i18nT("Yes") : i18nT("No");
  if (typeof value === "number") return String(value);
  if (typeof value === "string") {
    return isUuidLike(value) ? i18nT("A linked item is set") : value;
  }
  if (Array.isArray(value)) {
    return i18nT("{value0} items", { value0: value.length });
  }
  return i18nT("{value0} values", { value0: Object.keys(value).length });
}

function humanizeNodeType(nodeType: string): string {
  return nodeType
    .replace(/[_:-]+/g, " ")
    .replace(/\b\w/g, (character) => character.toUpperCase());
}
