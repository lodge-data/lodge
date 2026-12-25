import { apiFetch } from "@/api/client";

export interface AgentProjectAsset {
  id: string;
  project_id: string;
  conversation_id: string | null;
  asset_kind: string;
  asset_id: string;
  display_name: string;
  summary: string | null;
  metadata_json: Record<string, unknown>;
  use_for?: string;
}

export interface PromoteConversationAssetInput {
  asset_kind: "document" | "datatable" | "file";
  asset_id: string;
  display_name: string;
  summary?: string | null;
  metadata_json?: Record<string, unknown>;
}

export function listConversationAssets(conversationId: string) {
  return apiFetch<AgentProjectAsset[]>(
    `/research/conversations/${conversationId}/assets`,
  );
}

export function promoteConversationAsset(
  conversationId: string,
  input: PromoteConversationAssetInput,
) {
  return apiFetch<AgentProjectAsset>(
    `/research/conversations/${conversationId}/assets`,
    {
      method: "POST",
      body: JSON.stringify(input),
    },
  );
}
