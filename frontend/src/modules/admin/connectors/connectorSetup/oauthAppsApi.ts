import { toast } from "sonner";
import { apiFetch } from "@/api/client";
import type { useI18n } from "@/lib/i18n";

/** Whether a provider's OAuth app is ready for a tenant.
 *  `ready_*` means users can authorize now; the other two need a tenant
 *  administrator to store the app's client ID and secret. */
export type OAuthAppStatus =
  | "ready_tenant_client"
  | "ready_deployment_client"
  | "needs_client"
  | "half_configured";

export interface OAuthAppConnector {
  connector_type: string;
  display_name: string;
  redirect_uri: string;
  scopes: string[];
  required_apis: string[];
}

export interface OAuthAppSetup {
  configuration_scope?: "platform" | "tenant";
  secret_namespace: string;
  app_name: string;
  console_url: string;
  steps: string[];
  status: OAuthAppStatus;
  connectors: OAuthAppConnector[];
}

export interface OAuthAppsRead {
  can_configure: boolean;
  apps: OAuthAppSetup[];
}

export function isOAuthAppReady(app: OAuthAppSetup): boolean {
  return (
    app.status === "ready_tenant_client" ||
    app.status === "ready_deployment_client"
  );
}

export function findOAuthApp(
  apps: OAuthAppSetup[],
  connectorType: string,
): OAuthAppSetup | null {
  return (
    apps.find((app) =>
      app.connectors.some((c) => c.connector_type === connectorType),
    ) ?? null
  );
}

/** Setup status for the project's tenant, or the caller's own tenant when
 *  no project is given (tenant administrators only). */
export function fetchOAuthApps(
  projectId: string | null,
  signal?: AbortSignal,
): Promise<OAuthAppsRead> {
  const query = projectId
    ? `?${new URLSearchParams({ project_id: projectId }).toString()}`
    : "";
  return apiFetch<OAuthAppsRead>(`/connectors/oauth/apps${query}`, { signal });
}

export function saveOAuthClient(
  connectorType: string,
  body: {
    project_id: string | null;
    client_id: string;
    client_secret: string;
    app_slug?: string;
    signing_secret?: string;
    environment?: "production" | "sandbox";
  },
  scope: "platform" | "tenant" = "tenant",
): Promise<OAuthAppSetup> {
  return apiFetch<OAuthAppSetup>(
    `/connectors/oauth/${encodeURIComponent(connectorType)}/${scope}-client`,
    { method: "PUT", body: JSON.stringify(body) },
  );
}

type Translate = ReturnType<typeof useI18n>["t"];

export function oauthAppStatusLabel(status: OAuthAppStatus, i18nT: Translate) {
  switch (status) {
    case "ready_tenant_client":
      return i18nT("Ready: your organisation's app");
    case "ready_deployment_client":
      return i18nT("Ready: Lodge's shared app");
    case "half_configured":
      return i18nT("Partly saved");
    case "needs_client":
      return i18nT("Needs setup");
  }
}

/** Every scope and provider API the app must allow, across its connectors. */
export function oauthAppRequirements(app: OAuthAppSetup): {
  scopes: string[];
  apis: string[];
} {
  return {
    scopes: [...new Set(app.connectors.flatMap((c) => c.scopes))],
    apis: [...new Set(app.connectors.flatMap((c) => c.required_apis))],
  };
}

/** Plain-text version of the checklist, for sending to an administrator. */
export function oauthAppInstructionsText(app: OAuthAppSetup): string {
  const { scopes, apis } = oauthAppRequirements(app);
  return [
    `${app.app_name} OAuth app for ${app.connectors.map((c) => c.display_name).join(", ")}`,
    `Console: ${app.console_url}`,
    ...app.steps.map((step, index) => `${index + 1}. ${step}`),
    "Redirect URIs:",
    ...app.connectors.map((c) => `  ${c.redirect_uri}`),
    ...(apis.length
      ? ["APIs to enable:", ...apis.map((api) => `  ${api}`)]
      : []),
    ...(scopes.length ? ["Scopes:", ...scopes.map((s) => `  ${s}`)] : []),
  ].join("\n");
}

export async function copyToClipboard(value: string, i18nT: Translate) {
  try {
    await navigator.clipboard.writeText(value);
    toast.success(i18nT("Copied"));
  } catch {
    toast.error(i18nT("Copy failed"));
  }
}
