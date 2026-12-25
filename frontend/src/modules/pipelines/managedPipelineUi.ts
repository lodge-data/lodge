import { defineSourceText, defineText, sourceText } from "@/lib/i18n";
import type { LocalizedText } from "@/lib/i18n";
import { assetOpenPath } from "@/modules/workspace/useOpenAsset";

export type PipelineTemplateId =
  "live_market_data" | "connector_to_table" | "transform_chain";

export interface ManagedPipelineDependencySpec {
  node_key: string;
  required?: boolean;
  on_failure?: string;
  include_upstream?: boolean;
}

export interface ManagedPipelineNodeSpec {
  node_key: string;
  node_type: string;
  display_name?: string;
  config: Record<string, unknown>;
  dependencies?: ManagedPipelineDependencySpec[];
  position?: Record<string, unknown>;
  enabled?: boolean;
}

export interface ManagedPipelineTriggerSpec {
  trigger_key: string;
  trigger_type: string;
  display_name?: string;
  config: Record<string, unknown>;
  enabled?: boolean;
  next_fire_at?: string | null;
}

export interface ManagedPipelineCreatePayload {
  project_id: string;
  name: string;
  description?: string | null;
  status: string;
  retry_policy: Record<string, unknown>;
  freshness_policy: Record<string, unknown>;
  nodes: ManagedPipelineNodeSpec[];
  triggers: ManagedPipelineTriggerSpec[];
}

export interface TemplateAssetSelection {
  // Multi-connector support: ``connectorIds`` is the source of truth
  // for connector-based templates. ``connectorId`` is preserved for
  // backwards compat with stored selections from the single-connector
  // era; ``buildTemplatePayload`` and ``missingTemplateRequirements``
  // canonicalise to ``connectorIds`` first and only fall through to
  // ``connectorId`` when the array is empty.
  connectorId?: string;
  connectorIds?: string[];
  transformId?: string;
  intervalMinutes?: number;
}

export interface PipelineTemplate {
  id: PipelineTemplateId;
  label: LocalizedText;
  description: LocalizedText;
  required: Array<keyof TemplateAssetSelection>;
}

export const PIPELINE_TEMPLATES: PipelineTemplate[] = [
  {
    id: "live_market_data",
    label: defineText("Live market data"),
    description: defineText(
      "Connector sync with manual and interval triggers.",
    ),
    required: ["connectorIds"],
  },
  {
    id: "connector_to_table",
    label: defineText("Connector to table"),
    description: defineText(
      "Governed connector materialization with completion runs.",
    ),
    required: ["connectorIds"],
  },
  {
    id: "transform_chain",
    label: defineText("Transform chain"),
    description: defineText("Runs a selected transform as a managed node."),
    required: ["transformId"],
  },
];

function cleanKey(value: string): string {
  const normalized = value
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "_")
    .replace(/^_+|_+$/g, "");
  if (!normalized) return "managed_pipeline";
  if (/^[a-z]/.test(normalized)) return normalized.slice(0, 96);
  return `p_${normalized}`.slice(0, 96);
}

function manualTrigger(): ManagedPipelineTriggerSpec {
  return {
    trigger_key: "manual",
    trigger_type: "manual",
    display_name: defineSourceText("Manual run"),
    config: {},
  };
}

function intervalTrigger(minutes: number): ManagedPipelineTriggerSpec {
  return {
    trigger_key: "scheduled",
    trigger_type: "interval",
    display_name: defineSourceText("Every {value0} minutes", {
      value0: minutes,
    }),
    config: { interval_minutes: minutes, jitter_seconds: 30 },
  };
}

/**
 * Resolve the connector IDs the template should use, preferring
 * ``connectorIds`` (the multi-connector source of truth) and falling
 * back to legacy single-``connectorId`` selections. Empty array when
 * neither is set, so callers can use ``length === 0`` as the
 * unsatisfied check.
 */
export function resolveConnectorIds(
  selection: TemplateAssetSelection,
): string[] {
  const fromList = (selection.connectorIds ?? []).filter(
    (id): id is string => typeof id === "string" && id.length > 0,
  );
  if (fromList.length > 0) return fromList;
  return selection.connectorId ? [selection.connectorId] : [];
}

export function missingTemplateRequirements(
  template: PipelineTemplate,
  selection: TemplateAssetSelection,
): string[] {
  return template.required.filter((field) => {
    if (field === "connectorIds") {
      return resolveConnectorIds(selection).length === 0;
    }
    const value = selection[field];
    return Array.isArray(value) ? value.length === 0 : !value;
  });
}

export function buildTemplatePayload(
  templateId: PipelineTemplateId,
  projectId: string,
  name: string,
  selection: TemplateAssetSelection,
): ManagedPipelineCreatePayload {
  const key = cleanKey(name);
  const intervalMinutes = selection.intervalMinutes ?? 15;
  const base = {
    project_id: projectId,
    name: name.trim(),
    status: "active",
    retry_policy: { max_attempts: 2 },
    freshness_policy: { max_lag_minutes: Math.max(intervalMinutes * 2, 30) },
  };

  switch (templateId) {
    case "live_market_data": {
      // Multi-connector: one connector_sync node per selected
      // connector. Stable suffix per id so two pipelines with the
      // same connector set don't fight for the node_key namespace.
      // Single-connector output stays byte-identical with the
      // pre-multi-connector shape (no trailing _1) so existing
      // pipelines round-trip unchanged.
      const connectorIds = resolveConnectorIds(selection);
      if (connectorIds.length === 0) {
        // Defensive guard: ``missingTemplateRequirements`` is the
        // primary check at the call site, but treating an empty
        // selection as a coding error at the build layer prevents
        // a future caller (a serialised draft, a test, an importer)
        // from silently producing a pipeline with zero nodes.
        throw new Error(
          defineSourceText("live_market_data requires at least one connector"),
        );
      }
      const isSingle = connectorIds.length === 1;
      return {
        ...base,
        description: sourceText(
          defineText("Managed live-ish connector polling for market data."),
        ),
        nodes: connectorIds.map((id, idx) => ({
          node_key: isSingle ? "sync_market" : `sync_market_${idx + 1}`,
          node_type: "connector_sync",
          display_name: isSingle
            ? defineSourceText("Sync market source")
            : defineSourceText("Sync market source {value0}", {
                value0: idx + 1,
              }),
          config: { connector_id: id },
        })),
        // Single shared interval trigger drives all connector_sync
        // nodes; one connector_completion trigger per connector so
        // each finishing-sync event re-runs the right node.
        triggers: [
          manualTrigger(),
          intervalTrigger(intervalMinutes),
          ...connectorIds.map((id, idx) => {
            const nodeKey = isSingle ? "sync_market" : `sync_market_${idx + 1}`;
            return {
              trigger_key: isSingle
                ? "after_connector_sync"
                : `after_connector_sync_${idx + 1}`,
              trigger_type: "connector_completion",
              display_name: isSingle
                ? defineSourceText("After connector sync")
                : defineSourceText("After connector sync {value0}", {
                    value0: idx + 1,
                  }),
              config: { connector_id: id, start_node_keys: [nodeKey] },
            };
          }),
        ],
      };
    }
    case "connector_to_table": {
      const connectorIds = resolveConnectorIds(selection);
      if (connectorIds.length === 0) {
        throw new Error(
          defineSourceText(
            "connector_to_table requires at least one connector",
          ),
        );
      }
      const isSingle = connectorIds.length === 1;
      return {
        ...base,
        description: sourceText(
          defineText(
            "Governed connector sync with downstream trigger visibility.",
          ),
        ),
        nodes: connectorIds.map((id, idx) => ({
          node_key: isSingle ? "sync_source" : `sync_source_${idx + 1}`,
          node_type: "connector_sync",
          display_name: isSingle
            ? defineSourceText("Sync source")
            : defineSourceText("Sync source {value0}", { value0: idx + 1 }),
          config: { connector_id: id },
        })),
        triggers: [
          manualTrigger(),
          ...connectorIds.map((id, idx) => {
            const nodeKey = isSingle ? "sync_source" : `sync_source_${idx + 1}`;
            return {
              trigger_key: isSingle
                ? "after_connector_sync"
                : `after_connector_sync_${idx + 1}`,
              trigger_type: "connector_completion",
              display_name: isSingle
                ? defineSourceText("After connector sync")
                : defineSourceText("After connector sync {value0}", {
                    value0: idx + 1,
                  }),
              config: { connector_id: id, start_node_keys: [nodeKey] },
            };
          }),
        ],
      };
    }
    case "transform_chain":
      return {
        ...base,
        description: sourceText(
          defineText("Managed transform run with replayable run records."),
        ),
        nodes: [
          {
            node_key: `${key}_transform`,
            node_type: "transform_run",
            display_name: defineSourceText("Run transform"),
            config: { transform_id: selection.transformId },
          },
        ],
        triggers: [manualTrigger()],
      };
  }
}

export function nodeTypeLabel(nodeType: string): string {
  const operationNodeLabels: Record<string, string> = {
    // "Action" is reserved for ontology operations; generated python
    // steps are functions over data, and labeling them "Action" made
    // the two indistinguishable on the canvas.
    function_run: defineSourceText("Python function"),
    property_writeback: defineSourceText("Write entity property"),
    video_annotations: defineSourceText("Publish video markers"),
    model_train: defineSourceText("Train model"),
    model_predict: defineSourceText("Predict"),
  };
  const actionLabel = operationNodeLabels[nodeType];
  if (actionLabel) return actionLabel;
  // Underscores -> spaces + capitalize first letter so "connector_sync"
  // reads as "Connector sync" anywhere the pipeline UI renders it.
  const spaced = nodeType.replace(/_/g, " ");
  return spaced.charAt(0).toUpperCase() + spaced.slice(1);
}

export function statusTone(status: string | null | undefined): string {
  switch (status) {
    case "active":
    case "succeeded":
    case "complete":
    case "completed":
      return "text-emerald-600";
    case "running":
    case "will_run":
    case "will_dispatch_async":
    case "will_run_after_dependencies":
      return "text-blue-600";
    case "paused":
    case "pending":
    case "satisfied_by_trigger":
      return "text-amber-600";
    case "failed":
    case "blocked":
      return "text-red-600";
    case "skipped":
    case "archived":
    case "cancelled":
      return "text-muted-foreground";
    default:
      return "text-muted-foreground";
  }
}

// Pipeline-internal kinds with no asset detail page of their own; everything
// else resolves through the assetKindMeta registry so routes live in one place.
const PIPELINE_LINKABLE_ASSET_KINDS = new Set([
  "datatable",
  "file",
  "document_workspace",
  "transform",
]);

export function outputHref(
  projectId: string,
  asset: { asset_kind?: unknown; asset_id?: unknown; materialized?: unknown },
): string | null {
  if (asset.materialized === false) return null;
  const kind = typeof asset.asset_kind === "string" ? asset.asset_kind : "";
  const id = typeof asset.asset_id === "string" ? asset.asset_id : "";
  if (!id) return null;
  // Writeback effects have no detail page; the run pane rendering this
  // link is already the surface where they are reviewed, so no link.
  if (kind === "managed_pipeline_writeback_effect") return null;
  // Mappings have no standalone detail page either; the project's asset
  // gallery is the stable home (mirrors ``assetKindMeta``).
  if (kind === "tabular_ontology_mapping")
    return `/projects/${projectId}/workspace`;
  if (kind === "ontology_projection_run") {
    return `/admin/ontology-studio?project_id=${projectId}&section=extraction&tab=runs&run_id=${id}`;
  }
  if (!PIPELINE_LINKABLE_ASSET_KINDS.has(kind)) return null;
  try {
    return assetOpenPath(kind, projectId, id);
  } catch {
    return null;
  }
}

export function isOperatorVisiblePipelineOutput(
  asset: Record<string, unknown>,
): boolean {
  return (
    asset.asset_kind !== "ingestion_job" &&
    asset.role !== "connector_sync_job" &&
    asset.hidden_from_operator_outputs !== true &&
    asset.internal_input_only !== true
  );
}

export function outputAssetLabel(
  asset: Record<string, unknown>,
  options: { includeNodeKey?: boolean } = {},
): string {
  const kind =
    typeof asset.asset_kind === "string" ? asset.asset_kind : "asset";
  const id = typeof asset.asset_id === "string" ? asset.asset_id : "";
  const role = typeof asset.role === "string" ? asset.role : "";
  const nodeKey = typeof asset.node_key === "string" ? asset.node_key : "";
  const name =
    (typeof asset.name === "string" && asset.name) ||
    (typeof asset.display_name === "string" && asset.display_name) ||
    (typeof asset.pg_table_name === "string" && asset.pg_table_name) ||
    "";
  const readableKind = kind.replace(/_/g, " ");
  let label: string;
  if (kind === "datatable") {
    label = name
      ? defineSourceText("DataTable: {value0}", { value0: name })
      : defineSourceText("DataTable");
  } else if (kind === "ontology_projection_run") {
    label = defineSourceText("Projection run: {value0}", {
      value0: id.slice(0, 8),
    });
  } else if (name) {
    label = `${readableKind}: ${name}`;
  } else {
    label = role ? role.replace(/_/g, " ") : readableKind;
  }
  return options.includeNodeKey && nodeKey ? `${label} (${nodeKey})` : label;
}
