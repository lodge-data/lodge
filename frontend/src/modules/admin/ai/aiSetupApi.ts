import { apiFetch } from "@/api/client";

export interface AIRouteStatus {
  provider: string | null;
  model: string | null;
  connected: boolean;
}

export interface AISetupStatus {
  customer_only: boolean;
  /** Whether the AI Lodge provides resolves for this organization right now.
   *  Always false for a customer-only organization. */
  lodge_ai_ready: boolean;
  agent: AIRouteStatus;
  embedding: AIRouteStatus & { locked: boolean };
  providers: { provider: string; label: string; key_saved: boolean }[];
  agent_models: { provider: string; model: string; vision: boolean }[];
  embedding_models: { provider: string; model: string; label: string }[];
}

export interface AIConnection {
  provider: string;
  model: string;
  /** Omitted: reuse the key already saved for this provider. */
  api_key?: string;
  /** Omitted: reuse the saved endpoint, else the provider default. */
  api_base?: string;
}

/** Providers whose endpoint is specific to the customer's own deployment. */
export const ENDPOINT_REQUIRED = new Set(["azure_openai", "custom"]);

export function getAISetup(): Promise<AISetupStatus> {
  return apiFetch<AISetupStatus>("/admin/ai-setup");
}

export function connectAgentModel(body: AIConnection): Promise<AISetupStatus> {
  return apiFetch<AISetupStatus>("/admin/ai-setup/agent", {
    method: "PUT",
    body: JSON.stringify(body),
  });
}

export function connectEmbeddingModel(body: AIConnection): Promise<AISetupStatus> {
  return apiFetch<AISetupStatus>("/admin/ai-setup/embedding", {
    method: "PUT",
    body: JSON.stringify(body),
  });
}

/** The request body for one route: blank key and endpoint fields are left out. */
export function connection(
  provider: string,
  model: string,
  apiKey: string,
  apiBase: string,
): AIConnection {
  return {
    provider,
    model,
    ...(apiKey.trim() ? { api_key: apiKey.trim() } : {}),
    ...(apiBase.trim() ? { api_base: apiBase.trim() } : {}),
  };
}
