import { useCallback, useEffect, useState } from "react";
import { apiFetch } from "@/api/client";
import type { ConnectorSyncSummary, ConnectorTypeSpec } from "@/api/types";
import {
  OPEN_POLICY,
  type ConnectedAccount,
  type ConnectionPolicy,
} from "@/modules/admin/connectors/connectorSetup/types";
import { defineSourceText } from "@/lib/i18n";

export interface ProjectConnection {
  id: string;
  account_id: string | null;
  connector_type: string;
  display_name: string;
  status: string;
  consecutive_failures: number;
  last_error_kind: string | null;
  last_sync_at: string | null;
  /** The most recent sync's summary, including any warnings it left. */
  last_sync_summary?: ConnectorSyncSummary | null;
  /** Received input no running pipeline reads yet (0 when one does). */
  waiting_events?: number;
  waiting_events_capped?: boolean;
  /** Why it waits: nothing listens, or the listening pipeline is paused. */
  waiting_reason?: "no_listener" | "listener_paused" | null;
  /** The paused pipeline that would read it. */
  waiting_pipeline_id?: string | null;
  /** Who saved the key a source holds itself; null when not recorded. */
  credentials_saved_by_name?: string | null;
  /** The provider account a key saved on this connection belongs to. */
  provider_login?: string | null;
  /** The account that key belonged to before someone switched it. */
  previous_provider_login?: string | null;
  /** What the source syncs (chosen folders, channels, projects…). */
  config_json?: Record<string, unknown> | null;
  /** Google Drive: the only files its syncs read when it is narrowed to
   *  files turned on one by one rather than picked. The server decides this
   *  with the sync's own rule. */
  reads_only_file_ids?: string[];
}

/** A teammate's account of this kind is shared with other projects but not
 *  this one. Only the provider kind and owner name are exposed. */
export interface AccountShareHint {
  connector_type: string;
  owner_name: string;
}

export interface ProjectConnectionsData {
  connections: ProjectConnection[];
  accounts: ConnectedAccount[];
  shareHints: AccountShareHint[];
  typeNames: Record<string, string>;
  types: ConnectorTypeSpec[];
  /** Grant names each connector type supports, "read" first. */
  supportedActions: Record<string, string[]>;
  policy: ConnectionPolicy;
  canShareTenant: boolean;
}

interface AccountsRead {
  accounts: ConnectedAccount[];
  share_hints: AccountShareHint[];
  supported_actions: Record<string, string[]>;
  policy: ConnectionPolicy;
  can_share_tenant: boolean;
}

/** Fired when something outside the Connections page changed a login, such
 *  as the app-level switch-account screen, so open lists load it again. */
const CONNECTIONS_CHANGED_EVENT = "lodge:connections-changed";

export function announceConnectionsChanged(): void {
  window.dispatchEvent(new Event(CONNECTIONS_CHANGED_EVENT));
}

/** Loads a project's connections, connected accounts and provider names in
 *  one pass. `reload` refetches after a connection is added or changed. */
export function useProjectConnections(projectId: string) {
  const [data, setData] = useState<ProjectConnectionsData | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [version, setVersion] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    setError(null);
    const id = encodeURIComponent(projectId);
    Promise.all([
      apiFetch<ProjectConnection[]>(`/connectors?project_id=${id}`, { signal }),
      apiFetch<AccountsRead>(`/connectors/accounts?project_id=${id}`, {
        signal,
      }),
      apiFetch<ConnectorTypeSpec[]>("/connectors/types", { signal }),
    ])
      .then(([connections, accounts, types]) => {
        if (signal.aborted) return;
        setData({
          connections,
          accounts: accounts.accounts.filter((item) =>
            ["active", "configuring", "revoked"].includes(item.status),
          ),
          shareHints: accounts.share_hints,
          typeNames: Object.fromEntries(
            types.map((item) => [item.connector_type, item.display_name]),
          ),
          types,
          supportedActions: accounts.supported_actions,
          policy: accounts.policy ?? OPEN_POLICY,
          canShareTenant: accounts.can_share_tenant,
        });
      })
      .catch((err) => {
        if (signal.aborted) return;
        setError(
          err instanceof Error
            ? err.message
            : defineSourceText("Could not load connections."),
        );
      });
    return () => controller.abort();
  }, [projectId, version]);
  const reload = useCallback(() => setVersion((value) => value + 1), []);
  useEffect(() => {
    window.addEventListener(CONNECTIONS_CHANGED_EVENT, reload);
    return () => window.removeEventListener(CONNECTIONS_CHANGED_EVENT, reload);
  }, [reload]);
  return { data, error, reload };
}
