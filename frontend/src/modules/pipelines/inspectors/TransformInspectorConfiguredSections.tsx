import { python } from "@codemirror/lang-python";
import CodeMirror from "@uiw/react-codemirror";

import {
  type ProjectDataTableSummary,
  type TransformSummary,
} from "@/modules/transforms/api";

import type {
  ManagedPipelineNodeRead,
  ManagedPipelineRunNodeRead,
} from "../api";
import {
  InspectorDisclosure,
  InspectorFact,
  InspectorHashChip,
  InspectorRelativeTime,
  InspectorSection,
} from "./Inspector";
import { RunNodeActivityDetails } from "./RunNodeActivityDetails";
import { PurgeNodeOutputsButton } from "./PurgeNodeOutputsButton";
import { RunNodeFailureDetails } from "./RunNodeFailureDetails";
import {
  OutputValue,
  PipelineRuntimeInputs,
  RunSummary,
} from "./TransformInspectorRuntime";
import { defineSourceText, useI18n } from "@/lib/i18n";

interface TransformInspectorConfiguredSectionsProps {
  node: ManagedPipelineNodeRead;
  nodeConfig: Record<string, unknown>;
  operationLabel: string;
  operationDescription: string | null;
  transform: TransformSummary;
  outputTable: ProjectDataTableSummary | null;
  projectId: string;
  runNode?: ManagedPipelineRunNodeRead | null;
  runtimeInputs: React.ComponentProps<typeof PipelineRuntimeInputs>["inputs"];
  source: string;
  colorScheme: React.ComponentProps<typeof CodeMirror>["theme"];
  onSourceChange: (value: string) => void;
}

const codeMirrorExtensions = [python()];

export function TransformInspectorConfiguredSections({
  node,
  nodeConfig,
  operationLabel,
  operationDescription,
  transform,
  outputTable,
  projectId,
  runNode,
  runtimeInputs,
  source,
  colorScheme,
  onSourceChange,
}: TransformInspectorConfiguredSectionsProps) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  return (
    <>
      <InspectorSection label={defineSourceText("Node binding")}>
        <InspectorFact
          label={defineSourceText("Pipeline binding")}
          value={node.enabled ? defineSourceText("Enabled") : defineSourceText("Disabled")}
          hint={defineSourceText("This node runs the selected transform when the canvas dependencies are satisfied.")}
        />
        <InspectorFact
          label={defineSourceText("Version policy")}
          value={
            nodeConfig.published_only
              ? defineSourceText("Published only")
              : defineSourceText("Latest saved transform")
          }
          hint={defineSourceText("This is the pipeline-level execution policy for the bound transform.")}
        />
      </InspectorSection>

      <InspectorSection label={defineSourceText("About")}>
        <InspectorFact
          label={defineSourceText("Operation")}
          value={operationLabel}
          hint={operationDescription ?? undefined}
        />
        <InspectorFact
          label={defineSourceText("Output")}
          value={
            <OutputValue
              transform={transform}
              outputTable={outputTable}
              projectId={projectId}
            />
          }
        />
        {transform.last_run_at && (
          <InspectorFact
            label={defineSourceText("Last run")}
            value={<InspectorRelativeTime iso={transform.last_run_at} />}
          />
        )}
      </InspectorSection>

      {runNode && (
        <InspectorSection label={defineSourceText("Last run on this pipeline")}>
          <div className="rounded border border-border bg-muted/20 px-3 py-2 text-meta">
            <RunSummary runNode={runNode} />
            <RunNodeFailureDetails runNode={runNode} />
            <RunNodeActivityDetails runNode={runNode} projectId={projectId} />
            {runNode.output_assets.length > 0 && (
              <PurgeNodeOutputsButton
                definitionId={runNode.definition_id}
                nodeKey={runNode.node_key}
                className="mt-2 border-t border-border pt-2"
              />
            )}
          </div>
        </InspectorSection>
      )}

      <InspectorSection label={defineSourceText("Inputs")}>
        {runtimeInputs.length > 0 ? (
          <PipelineRuntimeInputs inputs={runtimeInputs} />
        ) : (
          <div className="rounded-md border border-dashed border-border bg-muted/20 p-3 text-xs text-muted-foreground">
            {i18nRich(
              "Draw arrows into this node to populate <tag0>{value0}</tag0> at pipeline run time. Static/manual transform inputs are still available in the full transform editor for standalone runs.",
              {
                value0: i18nT("inputs"),
                tag0: (chunks) => <code>{chunks}</code>,
              },
            )}
          </div>
        )}
      </InspectorSection>

      <InspectorSection label={defineSourceText("Source")}>
        <CodeMirror
          value={source}
          height="280px"
          theme={colorScheme}
          extensions={codeMirrorExtensions}
          onChange={(value) => onSourceChange(value)}
          className="border-input mt-1 overflow-hidden rounded-md border text-xs [&_.cm-focused]:outline-none [&_.cm-scroller]:font-mono"
        />
      </InspectorSection>

      <InspectorDisclosure summary={defineSourceText("Details")}>
        <div className="space-y-1.5">
          <InspectorFact
            label={defineSourceText("Transform ID")}
            value={<InspectorHashChip value={transform.id} />}
          />
          <InspectorFact
            label={defineSourceText("Schedule")}
            value={
              transform.schedule_cron ? (
                <span className="font-mono text-label">
                  {transform.schedule_cron}
                </span>
              ) : (
                <span className="text-muted-foreground">
                  {i18nT("On demand")}
                </span>
              )
            }
          />
          <InspectorFact
            label={defineSourceText("Auto-rerun on upstream")}
            value={transform.auto_rerun_on_upstream ? defineSourceText("Yes") : defineSourceText("No")}
          />
          <InspectorFact
            label={defineSourceText("Published version")}
            value={
              transform.published_version_id ? (
                <InspectorHashChip value={transform.published_version_id} />
              ) : (
                <span className="text-muted-foreground">
                  {i18nT("Unpublished")}
                </span>
              )
            }
          />
        </div>
      </InspectorDisclosure>
    </>
  );
}
