import { apiFetch } from "@/api/client";
import type {
  ConnectorSyncRun,
  DownstreamTransformRunSummary,
} from "@/api/types";

export type { ConnectorSyncRun, DownstreamTransformRunSummary };

// ---------------------------------------------------------------------------
// Inline ontology proposal flow
// ---------------------------------------------------------------------------

/** Generate a fresh proposal for a table. Wraps the existing endpoint
 *  so the inline UI doesn't need to import from tabular-ontology/api. */
export function generateOntologyProposal(
  projectId: string,
  datatableId: string,
  options: {
    useLLM?: boolean;
    refreshProfile?: boolean;
    requireLLM?: boolean;
  } = {},
) {
  return apiFetch<{
    id: string;
    project_id: string;
    datatable_id: string;
    status: string;
    title: string;
    mapping_config: Record<string, unknown>;
    confidence: number;
    warnings: string[];
  }>(`/projects/${projectId}/ontology/tabular/proposals`, {
    method: "POST",
    body: JSON.stringify({
      datatable_id: datatableId,
      use_llm: options.useLLM ?? true,
      refresh_profile: options.refreshProfile ?? false,
      require_llm: options.requireLLM ?? false,
    }),
  });
}

// ---------------------------------------------------------------------------
// Connector preview (predicted downstream for a never-synced connector)
// ---------------------------------------------------------------------------

export interface ConnectorPreviewPredictedTable {
  name: string;
  exists: boolean;
  would_collide_with_connector_id: string | null;
}

export interface ConnectorPreviewTriggeredPipeline {
  definition_id: string;
  name: string;
  trigger_enabled: boolean;
}

export interface ConnectorPreviewTriggeredMapping {
  mapping_id: string;
  datatable_name: string;
  entity_type: string | null;
  status: string;
}

export interface ConnectorPreview {
  validation: {
    ok: boolean;
    errors: Array<{ field: string | null; message: string }>;
    warnings: Array<{ field: string | null; message: string }>;
  };
  output_kinds: Array<"tables" | "documents">;
  predicted_tables: ConnectorPreviewPredictedTable[] | null;
  triggered_pipelines: ConnectorPreviewTriggeredPipeline[];
  triggered_mappings: ConnectorPreviewTriggeredMapping[];
  freshness_projection: {
    sync_cadence_minutes: number | null;
    downstream_warn_minutes: number | null;
    downstream_fail_minutes: number | null;
    mismatch_warning: string | null;
  };
  shadow_warning: {
    existing_connector_id: string;
    existing_connector_name: string;
    overlap: string;
  } | null;
  quota_projection: {
    est_syncs_per_month: number | null;
    notes: string;
  };
}

