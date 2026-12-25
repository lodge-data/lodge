import { useCallback, useEffect, useRef, useState } from "react";
import { ConnectionRequiredPrompt } from "./ConnectionRequiredPrompt";
import { AddConnectorDialog } from "./AddConnectorDialog";
import type {
  ConnectionRequirement,
  RequestConnection,
} from "./contextualConnection";
import { defineSourceText } from "@/lib/i18n";

interface Pending {
  requirement: ConnectionRequirement;
  showPrompt: boolean;
  finish: (connectorId: string | null) => void;
  connect: () => void;
  close: () => void;
}

/** The host owns OAuth and keeps tokens out of embedded application code. */
export function useContextualConnection(projectId: string) {
  const [pending, setPending] = useState<Pending | null>(null);
  const active = useRef<Pending | null>(null);
  const open = useCallback(
    (
      requirement: ConnectionRequirement,
      signal: AbortSignal,
      prompt: boolean,
    ) => {
      if (signal.aborted || active.current) return Promise.resolve(null);
      return new Promise<string | null>((resolve) => {
        const finish = (connectorId: string | null) => {
          if (active.current !== entry) return;
          signal.removeEventListener("abort", cancel);
          active.current = null;
          setPending(null);
          resolve(connectorId);
        };
        const cancel = () => finish(null);
        const entry: Pending = {
          requirement,
          showPrompt: prompt,
          finish,
          connect: () => {
            if (active.current === entry && !signal.aborted)
              setPending({ ...entry, showPrompt: false });
          },
          close: () => {
            if (active.current !== entry) return;
            if (!prompt) return finish(null);
            setPending({ ...entry, showPrompt: true });
          },
        };
        active.current = entry;
        signal.addEventListener("abort", cancel, { once: true });
        setPending(entry);
      });
    },
    [],
  );
  const request: RequestConnection = useCallback(
    (requirement, signal) => open(requirement, signal, false),
    [open],
  );
  const prompt: RequestConnection = useCallback(
    (requirement, signal) => open(requirement, signal, true),
    [open],
  );
  useEffect(() => () => active.current?.finish(null), [projectId]);
  const dialog = pending?.showPrompt ? (
    <ConnectionRequiredPrompt
      reason={pending.requirement.reason}
      onConnect={pending.connect}
      onCancel={() => pending.finish(null)}
    />
  ) : pending ? (
    <AddConnectorDialog
      projects={[{ id: projectId, name: defineSourceText("Current project") }]}
      initialProjectId={projectId}
      initialConnectorType={pending.requirement.connector_type}
      requiredActions={pending.requirement.actions}
      requireBackground={pending.requirement.background}
      lockProjectId
      oauthNext={window.location.pathname + window.location.search}
      onClose={pending.close}
      onCreated={(connector) => pending.finish(connector.id)}
    />
  ) : null;
  return { request, prompt, dialog };
}
