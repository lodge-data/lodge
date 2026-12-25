import { useEffect, useState } from "react";
import { apiFetch } from "@/api/client";
import type { ConnectorTypeSpec } from "@/api/types";
import {
  OPEN_POLICY,
  runsScheduledPipelines,
  type ConnectionPolicy,
  type ConnectedAccount,
} from "./types";
import {
  fetchOAuthApps,
  findOAuthApp,
  isOAuthAppReady,
  type OAuthAppSetup,
} from "./oauthAppsApi";

export function useConnectionOptions(
  projectId: string,
  selectedSpec: ConnectorTypeSpec | null,
  requiredActions: string[],
  requireBackground: boolean,
) {
  const [accountOptions, setAccountOptions] = useState<ConnectedAccount[]>([]);
  const [policy, setPolicy] = useState<ConnectionPolicy>(OPEN_POLICY);
  const [supportedActions, setSupportedActions] = useState<string[]>(["read"]);
  const [canShareTenant, setCanShareTenant] = useState(false);
  const [connectionCheck, setConnectionCheck] = useState<
    "loading" | "ready" | "unavailable" | "error"
  >("loading");
  const [oauthApp, setOAuthApp] = useState<OAuthAppSetup | null>(null);
  const [canConfigureProvider, setCanConfigureProvider] = useState(false);
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    if (!projectId || !selectedSpec) return;
    const controller = new AbortController();
    setConnectionCheck("loading");
    setOAuthApp(null);
    setCanConfigureProvider(false);
    setCanShareTenant(false);
    setAccountOptions([]);
    Promise.all([
      apiFetch<{
        accounts: typeof accountOptions;
        can_share_tenant: boolean;
        policy: ConnectionPolicy;
        supported_actions: Record<string, string[]>;
      }>(`/connectors/accounts?project_id=${encodeURIComponent(projectId)}`, {
        signal: controller.signal,
      }),
      selectedSpec.supports_oauth
        ? fetchOAuthApps(projectId, controller.signal)
        : Promise.resolve(null),
    ])
      .then(([accounts, oauth]) => {
        if (controller.signal.aborted) return;
        setAccountOptions(
          accounts.accounts.filter(
            (account) =>
              ["active", "configuring"].includes(account.status) &&
              requiredActions.every((action) =>
                account.allowed_actions.includes(action),
              ) &&
              (!requireBackground || runsScheduledPipelines(account)),
          ),
        );
        setCanShareTenant(accounts.can_share_tenant);
        setPolicy(accounts.policy);
        setSupportedActions(
          accounts.supported_actions[selectedSpec.connector_type] ?? ["read"],
        );
        const app = oauth
          ? findOAuthApp(oauth.apps, selectedSpec.connector_type)
          : null;
        setOAuthApp(app);
        setCanConfigureProvider(oauth?.can_configure ?? false);
        setConnectionCheck(
          !selectedSpec.supports_oauth || (app && isOAuthAppReady(app))
            ? "ready"
            : "unavailable",
        );
      })
      .catch(() => {
        if (!controller.signal.aborted) setConnectionCheck("error");
      });
    return () => controller.abort();
  }, [projectId, selectedSpec, retry, requiredActions, requireBackground]);

  return {
    accountOptions,
    setAccountOptions,
    policy,
    canShareTenant,
    supportedActions,
    connectionCheck,
    setRetry,
    oauthApp,
    canConfigureProvider,
  };
}
