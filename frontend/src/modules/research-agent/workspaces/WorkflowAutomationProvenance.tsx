import type {
  AdminConnector,
  ManagedPipelineAssetLineageEdge,
  ManagedPipelineGraphNode,
  ManagedPipelineNodeRead,
  FunctionRead,
} from "@/modules/pipelines/api";
import type { AgentProjectAsset } from "@/modules/research-agent/conversationAssetsApi";
import { outputAssetLabel } from "@/modules/pipelines/managedPipelineUi";
import { nodeAssetLineageLines } from "./WorkflowAutomationProvenanceModel";
import { defineSourceText, useI18n, getActiveLocale } from "@/lib/i18n";

export function NodeProvenancePanel({
  node,
  graphNode,
  nodesByKey,
  connectorsById,
  functionAsset,
  contextAssets = [],
  lineageEdges = [],
}: {
  node: ManagedPipelineNodeRead;
  graphNode: ManagedPipelineGraphNode | null;
  nodesByKey: Map<string, ManagedPipelineNodeRead>;
  connectorsById: Map<string, AdminConnector>;
  functionAsset: FunctionRead | null;
  contextAssets?: AgentProjectAsset[];
  lineageEdges?: ManagedPipelineAssetLineageEdge[];
}) {
  const { t: i18nT } = useI18n();
  const source = nodeSourceSummary(node, functionAsset, connectorsById);
  const inputLabels = resolvedInputLabels(node, graphNode, nodesByKey);
  const outputLabels = resolvedOutputLabels(node, graphNode);
  const runStatus = lastRunStatus(graphNode);
  const chain = sourceChain(
    node,
    graphNode,
    nodesByKey,
    connectorsById,
    functionAsset,
    lineageEdges,
  );
  const safeguards = governedBoundaryFacts(node, functionAsset);
  const contextLines = contextAssetLines(contextAssets);

  return (
    <div className="rounded border border-border bg-background p-2 text-xs">
      <div className="mb-2 font-medium text-foreground">
        {i18nT("Source chain")}
      </div>
      <ol className="space-y-1.5">
        {chain.map((item, index) => (
          <li key={`${index}-${item}`} className="flex gap-2">
            <span className="mt-0.5 h-4 w-4 shrink-0 rounded-full border border-border text-center text-caption leading-4 text-muted-foreground">
              {index + 1}
            </span>
            <span className="min-w-0 text-foreground">{item}</span>
          </li>
        ))}
      </ol>
      {contextLines.length > 0 ? (
        <div className="mt-3 border-t border-border pt-2">
          <div className="mb-1.5 font-medium text-foreground">
            {i18nT("Workflow context")}
          </div>
          <ul className="space-y-1">
            {contextLines.map((line) => (
              <li key={line} className="text-foreground">
                {line}
              </li>
            ))}
          </ul>
        </div>
      ) : null}
      <div className="mt-3 space-y-1.5 border-t border-border pt-2">
        <ProvenanceRow label={defineSourceText("Boundary")} value={source} />
        <ProvenanceRow
          label={defineSourceText("Inputs")}
          value={listOrFallback(
            inputLabels,
            "Starts from its trigger or configured source",
          )}
        />
        <ProvenanceRow
          label={defineSourceText("Output")}
          value={listOrFallback(
            outputLabels,
            "Output will be recorded after a successful run",
          )}
        />
        <ProvenanceRow label={defineSourceText("Controls")} value={safeguards} />
        <ProvenanceRow label={defineSourceText("Latest run")} value={runStatus ?? defineSourceText("No run yet")} />
      </div>
    </div>
  );
}

function ProvenanceRow({ label, value }: { label: string; value: string }) {
  return (
    <div className="grid grid-cols-[70px_minmax(0,1fr)] gap-2">
      <div className="text-muted-foreground">{label}</div>
      <div className="min-w-0 text-foreground">{value}</div>
    </div>
  );
}

function sourceChain(
  node: ManagedPipelineNodeRead,
  graphNode: ManagedPipelineGraphNode | null,
  nodesByKey: Map<string, ManagedPipelineNodeRead>,
  connectorsById: Map<string, AdminConnector>,
  functionAsset: FunctionRead | null,
  lineageEdges: ManagedPipelineAssetLineageEdge[],
): string[] {
  const inputs = resolvedInputLabels(node, graphNode, nodesByKey);
  const outputs = resolvedOutputLabels(node, graphNode);
  const chain: string[] = [];
  if (node.node_type === "connector_sync") {
    const connectorId = stringValue(node.config.connector_id);
    const connector = connectorId
      ? (connectorsById.get(connectorId) ?? null)
      : null;
    chain.push(
      connector
        ? `${connector.display_name} supplies governed ${connector.connector_type} data.`
        : "A prewritten Lodge connector supplies the source data.",
    );
    chain.push(
      `${listOrFallback(outputs, "The connector output")} becomes the managed pipeline input.`,
    );
    return chain;
  }
  if (inputs.length > 0) {
    chain.push(`Reads ${inputs.join(", ")} from upstream managed steps.`);
  } else {
    chain.push(
      "Starts from the workflow trigger or a configured first-party source.",
    );
  }
  if (node.node_type === "function_run") {
    chain.push(functionAssetSummary(functionAsset, node));
  } else if (isWritebackNode(node)) {
    chain.push(
      `Hands the result to prebuilt ${readableType(node.node_type)} writeback handling.`,
    );
  } else {
    chain.push(`Runs managed ${readableType(node.node_type)} handling.`);
  }
  chain.push(
    `Records ${listOrFallback(outputs, "its output")} for downstream use and lineage.`,
  );
  return unique([
    ...chain,
    ...nodeAssetLineageLines(graphNode, lineageEdges),
  ]).slice(0, 6);
}

function functionAssetSummary(
  functionAsset: FunctionRead | null,
  node: ManagedPipelineNodeRead,
): string {
  if (!functionAsset)
    return defineSourceText("Runs generated transform code through a registered functionAsset interface.");
  const settings = settingLabels(node, functionAsset);
  const packageState = packageAccessSummary(functionAsset);
  const contract = defineSourceText(
    "{inputCount, plural, one {# declared input} other {# declared inputs}} and {outputCount, plural, one {# declared output} other {# declared outputs}}",
    {
      inputCount: functionAsset.input_schema.length,
      outputCount: functionAsset.output_schema.length,
    },
  );
  const settingsText =
    settings.length > 0
      ? defineSourceText(" Settings: {settings}.", {
          settings: settings.join(", "),
        })
      : "";
  return defineSourceText("Transforms with generated functionAsset {value0}; {value1}; {value2}.{value3}", { value0: functionAsset.name, value1: contract, value2: packageState, value3: settingsText });
}

function governedBoundaryFacts(
  node: ManagedPipelineNodeRead,
  functionAsset: FunctionRead | null,
): string {
  if (node.node_type === "connector_sync") {
    return "Source access is handled by a configured first-party connector";
  }
  if (isWritebackNode(node)) {
    return "External write is handled by a prebuilt writeback node";
  }
  if (node.node_type === "function_run") {
    return functionAsset
      ? `Generated code uses run(context), ${packageAccessSummary(functionAsset)}`
      : "Generated code must use the registered run(context) functionAsset interface";
  }
  return "Managed node configuration is audited with the workflow definition";
}

function settingLabels(
  node: ManagedPipelineNodeRead,
  functionAsset: FunctionRead,
): string[] {
  const settings = recordValue(node.config.settings);
  if (!settings) return [];
  const properties = recordValue(functionAsset.settings_schema.properties);
  return Object.keys(settings).map((key) => {
    const property = properties ? recordValue(properties[key]) : null;
    const title = stringValue(property?.title);
    return title || key.replace(/_/g, " ");
  });
}

function packageAccessSummary(functionAsset: FunctionRead): string {
  const requests = functionAsset.package_requests ?? [];
  if (requests.length === 0) {
    return functionAsset.package_requirements.length > 0
      ? defineSourceText("packages already approved")
      : defineSourceText("standard approved packages only");
  }
  const pending = requests.filter((request) => request.status !== "approved");
  if (pending.length === 0) return defineSourceText("packages approved");
  return defineSourceText(
    "{count, plural, one {# package request waiting for review} other {# package requests waiting for review}}",
    { count: pending.length },
  );
}

function nodeSourceSummary(
  node: ManagedPipelineNodeRead,
  functionAsset: FunctionRead | null,
  connectorsById: Map<string, AdminConnector>,
): string {
  if (node.node_type === "connector_sync") {
    const connectorId = stringValue(node.config.connector_id);
    const connector = connectorId
      ? (connectorsById.get(connectorId) ?? null)
      : null;
    if (connector) {
      return defineSourceText("Ingests through {value0} ({value1}, {value2})", { value0: connector.display_name, value1: connector.connector_type, value2: connector.status });
    }
    return connectorId
      ? defineSourceText("Ingests through configured connector {value0}", { value0: shortId(connectorId) })
      : defineSourceText("Ingests through a configured connector");
  }
  if (node.node_type === "function_run") {
    return functionAsset
      ? defineSourceText("Transforms with generated functionAsset {value0}", { value0: functionAsset.name })
      : defineSourceText("Transforms with a generated functionAsset");
  }
  if (
    node.node_type.includes("writeback") ||
    node.node_type.includes("output")
  ) {
    return defineSourceText("Writes through prebuilt {value0} handling", { value0: readableType(node.node_type) });
  }
  if (
    node.node_type.includes("notification") ||
    node.node_type.includes("webhook")
  ) {
    return defineSourceText("Sends through prebuilt {value0} handling", { value0: readableType(node.node_type) });
  }
  return defineSourceText("Runs managed {value0} step", { value0: readableType(node.node_type) });
}

function resolvedInputLabels(
  node: ManagedPipelineNodeRead,
  graphNode: ManagedPipelineGraphNode | null,
  nodesByKey: Map<string, ManagedPipelineNodeRead>,
): string[] {
  const labels: string[] = [];
  const upstreamKeys = new Set<string>();
  for (const dependency of node.dependencies)
    upstreamKeys.add(dependency.node_key);
  if (graphNode?.upstream_node_key)
    upstreamKeys.add(graphNode.upstream_node_key);
  for (const key of graphNode?.upstream_node_keys ?? []) upstreamKeys.add(key);
  for (const key of upstreamKeys) {
    const upstream = nodesByKey.get(key);
    labels.push(upstream?.display_name || key);
  }
  for (const asset of graphNode?.declared_inputs ?? []) {
    labels.push(declaredAssetLabel(asset));
  }
  return unique(labels);
}

function resolvedOutputLabels(
  node: ManagedPipelineNodeRead,
  graphNode: ManagedPipelineGraphNode | null,
): string[] {
  const concrete = outputAssetsFromLastRun(graphNode).map((asset) =>
    outputAssetLabel(asset),
  );
  if (concrete.length > 0) return unique(concrete);
  return graphNode?.declared_output
    ? [declaredAssetLabel(graphNode.declared_output)]
    : [node.display_name || node.node_key];
}

function contextAssetLines(assets: AgentProjectAsset[]): string[] {
  return assets.slice(0, 4).map((asset) => {
    const kind = readableType(asset.asset_kind);
    const name = asset.display_name || kind;
    const source = attachmentSource(asset);
    const purpose = asset.use_for
      ? defineSourceText("; used for {purpose}", { purpose: asset.use_for })
      : "";
    const saved = attachmentPersistence(asset);
    return defineSourceText(
      "{name} ({kind}) {source}{saved}{purpose}.",
      { name, kind, source, saved, purpose },
    );
  });
}

function attachmentSource(asset: AgentProjectAsset): string {
  const source = stringValue(asset.metadata_json.source);
  if (
    source === "research_chat_upload" ||
    source === "research_composer_upload"
  ) {
    return "came from a chat upload";
  }
  if (source === "agent_workflow_generation")
    return "was generated by the agent";
  return "is linked to this chat";
}

function attachmentPersistence(asset: AgentProjectAsset): string {
  const status = stringValue(asset.metadata_json.upload_status);
  const error = stringValue(asset.metadata_json.upload_error);
  const chunks = asset.metadata_json.chunk_count;
  if (status === "skipped" && error === "pending_embedding") {
    return " with the original blob saved for later embedding";
  }
  // Deferred heavy uploads: document staged, background job indexing.
  if (status === "pending") return " with content still being indexed";
  if (typeof chunks === "number" && chunks > 0) {
    return defineSourceText(
      " with {count, plural, one {# indexed chunk} other {# indexed chunks}}",
      { count: chunks },
    );
  }
  if (status === "processed") return " with indexed content";
  return "";
}

function outputAssetsFromLastRun(
  graphNode: ManagedPipelineGraphNode | null,
): Array<Record<string, unknown>> {
  const outputAssets = graphNode?.last_run?.output_assets;
  if (!Array.isArray(outputAssets)) return [];
  return outputAssets.filter(
    (asset): asset is Record<string, unknown> =>
      asset !== null && typeof asset === "object" && !Array.isArray(asset),
  );
}

function declaredAssetLabel(asset: {
  asset_kind: string;
  asset_id: string | null;
  display_name: string | null;
  role: string | null;
}): string {
  const name = asset.display_name || asset.role;
  const kind = readableType(asset.asset_kind);
  if (name) return `${kind}: ${name}`;
  return asset.asset_id ? `${kind}: ${shortId(asset.asset_id)}` : defineSourceText("{value0} set", { value0: kind });
}

function lastRunStatus(
  graphNode: ManagedPipelineGraphNode | null,
): string | null {
  const run = graphNode?.last_run;
  if (!run) return null;
  const status = stringValue(run.status) ?? "recorded";
  const finishedAt = stringValue(run.finished_at);
  const startedAt = stringValue(run.started_at);
  const timestamp = finishedAt ?? startedAt;
  return timestamp
    ? defineSourceText("{status} at {timestamp}", {
        status,
        timestamp: new Date(timestamp).toLocaleString(getActiveLocale()),
      })
    : status;
}

function stringValue(value: unknown): string | null {
  return typeof value === "string" && value.trim() ? value.trim() : null;
}

function recordValue(value: unknown): Record<string, unknown> | null {
  return value !== null && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

function isWritebackNode(node: ManagedPipelineNodeRead): boolean {
  return (
    node.node_type === "datatable_materialization" ||
    node.node_type.includes("writeback") ||
    node.node_type.includes("output") ||
    node.node_type.includes("notification") ||
    node.node_type.includes("webhook")
  );
}

function listOrFallback(values: string[], fallback: string): string {
  return values.length > 0 ? values.join(", ") : fallback;
}

function readableType(value: string): string {
  return value.replace(/_/g, " ");
}

function shortId(value: string): string {
  return value.length > 10 ? value.slice(0, 8) : value;
}

function unique(values: string[]): string[] {
  const seen = new Set<string>();
  return values.filter((value) => {
    if (!value || seen.has(value)) return false;
    seen.add(value);
    return true;
  });
}
