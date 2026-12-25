import { useEffect, useRef, useState } from "react";
import { useLocation } from "react-router-dom";

import { apiFetch } from "@/api/client";
import {
  onLoginIdentityChanged,
  type LoginIdentityChanged,
} from "@/api/loginIdentityChanged";
import type { ConnectorTypeSpec } from "@/api/types";
import { LoginMismatchDialog } from "./directory/LoginMismatchDialog";
import { mismatchFromChange, projectIdFromPath } from "./directory/loginIdentity";
import { announceConnectionsChanged } from "./useProjectConnections";

interface Shown {
  change: LoginIdentityChanged;
  provider: string;
  connections: string[] | null;
  hidden: number;
}

async function describe(
  change: LoginIdentityChanged,
  projectId: string | null,
): Promise<Omit<Shown, "change">> {
  const [types, uses] = await Promise.all([
    apiFetch<ConnectorTypeSpec[]>("/connectors/types").catch(() => null),
    (change.targetKind === "account"
      ? projectId
        ? apiFetch<{ connections: { name: string }[]; hidden: number | null }>(
            `/connectors/accounts/${encodeURIComponent(change.targetId)}/uses?project_id=${encodeURIComponent(projectId)}`,
          ).then((read) => ({
            names: read.connections.map((item) => item.name),
            hidden: read.hidden ?? 0,
          }))
        : Promise.resolve(null)
      : apiFetch<{ display_name: string }>(
          `/connectors/${encodeURIComponent(change.targetId)}`,
        ).then((read) => ({ names: [read.display_name], hidden: 0 }))
    ).catch(() => null),
  ]);
  return {
    provider:
      types?.find((item) => item.connector_type === change.connectorType)?.display_name ??
      change.connectorType,
    connections: uses?.names ?? null,
    hidden: uses?.hidden ?? 0,
  };
}

/**
 * Shows the switch-account screen whenever any save is refused because the
 * new key belongs to another provider account. Mounted once at the app root,
 * so every credential editor gets it without wiring of its own. One refusal
 * opens it once, however many times it is announced.
 */
export function LoginMismatchHost() {
  const { pathname } = useLocation();
  const projectId = projectIdFromPath(pathname);
  const [shown, setShown] = useState<Shown | null>(null);
  const seen = useRef(new Set<string>());
  const projectRef = useRef(projectId);
  projectRef.current = projectId;

  useEffect(
    () =>
      onLoginIdentityChanged((change) => {
        const key = change.pendingId ?? `${change.targetKind}:${change.targetId}:${change.newIdentity}`;
        if (seen.current.has(key)) return;
        seen.current.add(key);
        void describe(change, projectRef.current).then((details) =>
          setShown({ change, ...details }),
        );
      }),
    [],
  );

  if (!shown) return null;
  return (
    <LoginMismatchDialog
      mismatch={mismatchFromChange(shown.change)}
      provider={shown.provider}
      projectId={projectId}
      connections={shown.connections}
      hidden={shown.hidden}
      onClose={() => setShown(null)}
      onSwitched={announceConnectionsChanged}
    />
  );
}
