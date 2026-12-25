import type { ConnectionAccess } from "@/modules/admin/connectors/connectorSetup/types";
import type { ManagedPipelineDefinition } from "./managedPipelineTypes";

/** Creating or binding the connection a pipeline's connector step syncs. */
export interface PipelineNodeConnectorCreatePayload {
  connector_type: string;
  display_name: string;
  config: Record<string, unknown>;
  credentials: Record<string, unknown>;
  reuse_credentials_from_connector_id?: string | null;
  /** A login already connected in this project, chosen in the setup dialog. */
  account_id?: string | null;
  /** Who may use a newly saved key, as chosen in the setup dialog. */
  access?: ConnectionAccess;
}

export interface PipelineNodeConnectorRead {
  id: string;
  project_id: string;
  connector_type: string;
  display_name: string;
  config_json: Record<string, unknown> | null;
  last_sync_at: string | null;
  status: string;
  consecutive_failures: number;
  last_error_at: string | null;
  last_error_kind: string | null;
  last_sync_summary: Record<string, unknown> | null;
  created_at: string;
  updated_at: string;
}

export interface PipelineNodeConnectorResponse {
  definition: ManagedPipelineDefinition;
  connector: PipelineNodeConnectorRead;
}

export interface PipelineNodeConnectorBindPayload {
  connector_id: string;
  connector_config?: Record<string, unknown> | null;
}
