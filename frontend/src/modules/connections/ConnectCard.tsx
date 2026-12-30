import { useEffect, useState } from "react";
import { useLocation } from "react-router-dom";
import { apiFetch } from "@/api/client";
import type { ConnectorTypeSpec } from "@/api/types";
import { Button } from "@/components/ui/button";
import { useActiveProject } from "@/hooks/useActiveProject";
import { defineSourceText } from "@/lib/i18n";
import { AddConnectorDialog } from "@/modules/admin/connectors/AddConnectorDialog";
import {
  fetchOAuthApps,
  findOAuthApp,
  isOAuthAppReady,
} from "@/modules/admin/connectors/connectorSetup/oauthAppsApi";
import { ConnectorLogo } from "@/modules/admin/connectors/ConnectorLogo";

export interface ConnectCardProps {
  projectId: string;
  connectorType: string;
  requireBackground?: boolean;
  onConnected: (connectorId: string) => void;
}

/** Compact "connect this source" row. Credentials are always entered in
 *  Lodge's own dialog, never in chat or in the calling surface. */
export function ConnectCard({
  projectId,
  connectorType,
  requireBackground = false,
  onConnected,
}: ConnectCardProps) {
  const location = useLocation();
  const { projects } = useActiveProject();
  const [spec, setSpec] = useState<ConnectorTypeSpec | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [open, setOpen] = useState(false);
  const [connected, setConnected] = useState(false);
  const [retry, setRetry] = useState(0);
  /** Whether signing in can work: some systems need setting up on this Lodge first. */
  const [signIn, setSignIn] = useState<"ready" | "set_up" | "unavailable">("ready");
  useEffect(() => {
    const controller = new AbortController();
    setError(null);
    setSpec(null);
    apiFetch<ConnectorTypeSpec>(
      `/connectors/types/${encodeURIComponent(connectorType)}`,
      { signal: controller.signal },
    )
      .then(async (item) => {
        if (item.supports_oauth && !item.api_key_alternative) {
          // The dialog says what is wrong if this cannot be read.
          const oauth = await fetchOAuthApps(projectId, controller.signal).catch(() => null);
          if (controller.signal.aborted) return;
          const app = oauth && findOAuthApp(oauth.apps, connectorType);
          if (oauth && !(app && isOAuthAppReady(app)))
            setSignIn(oauth.can_configure && app ? "set_up" : "unavailable");
          else setSignIn("ready");
        }
        if (!controller.signal.aborted) setSpec(item);
      })
      .catch((err) => {
        if (!controller.signal.aborted)
          setError(
            err instanceof Error
              ? err.message
              : defineSourceText("This connection is unavailable."),
          );
      });
    return () => controller.abort();
  }, [connectorType, projectId, retry]);
  const project = projects.find((item) => item.id === projectId);
  const dialogProjects = [
    { id: projectId, name: project?.name ?? defineSourceText("This project") },
  ];
  return (
    <div
      className="flex min-w-0 items-center gap-3 rounded border px-3 py-2"
      data-testid="connect-card"
    >
      <ConnectorLogo connectorType={connectorType} size={24} />
      <div className="min-w-0 flex-1 text-sm">
        <div className="break-words font-medium">
          {spec?.display_name ?? connectorType}
        </div>
        {error && (
          <div role="alert" className="text-xs text-destructive">
            {error}
          </div>
        )}
        {spec && signIn !== "ready" && !connected && (
          <div className="text-xs text-muted-foreground">
            {signIn === "set_up"
              ? defineSourceText("Sign-in has to be set up on this Lodge first.")
              : defineSourceText("Sign-in is not set up on this Lodge. An administrator can turn it on.")}
          </div>
        )}
        {connected && (
          <div role="status" className="text-xs text-muted-foreground">
            {defineSourceText("Connected.")}
          </div>
        )}
      </div>
      {error ? (
        <Button
          size="sm"
          variant="outline"
          onClick={() => setRetry((value) => value + 1)}
        >
          {defineSourceText("Try again")}
        </Button>
      ) : signIn === "unavailable" && !connected ? null : (
        <Button
          size="sm"
          variant={connected ? "outline" : "default"}
          disabled={!spec}
          onClick={() => setOpen(true)}
        >
          {connected
            ? defineSourceText("Connect another")
            : signIn === "set_up"
              ? defineSourceText("Set up")
              : defineSourceText("Connect")}
        </Button>
      )}
      {open && spec && (
        <AddConnectorDialog
          projects={dialogProjects}
          initialProjectId={projectId}
          initialConnectorType={connectorType}
          requireBackground={requireBackground}
          lockProjectId
          oauthNext={`${location.pathname}${location.search}`}
          onClose={() => setOpen(false)}
          onCreated={(connector) => {
            setOpen(false);
            setConnected(true);
            onConnected(connector.id);
          }}
        />
      )}
    </div>
  );
}
