import { useEffect, useRef, useState } from "react";

import { apiFetch } from "@/api/client";
import type { ConnectorTypeSpec, SchemaFormValue } from "@/api/types";
import { defineSourceText } from "@/lib/i18n";
import { connectOAuthAccount } from "./connectOAuthAccount";
import type { ConnectedAccount, ConnectionAccess } from "./types";

/**
 * Handles provider OAuth sign-in from the guided connection wizard and the
 * optional one-click rebind when existing connections on the same provider
 * cannot read their files.
 */
export function useOAuthAccountSignIn({
  projectId,
  selectedSpec,
  effectiveConfig,
  access,
  oauthNext,
  loginHint,
  brokenConnections,
  setAccountOptions,
  onSignedIn,
  onRebound,
  onClose,
}: {
  projectId: string;
  selectedSpec: ConnectorTypeSpec | null;
  effectiveConfig: SchemaFormValue;
  access: ConnectionAccess;
  oauthNext: string;
  loginHint?: string;
  brokenConnections: { id: string; display_name: string }[];
  setAccountOptions: (accounts: ConnectedAccount[]) => void;
  onSignedIn: (account: ConnectedAccount, hasBroken: boolean) => void;
  onRebound?: () => void;
  onClose: () => void;
}) {
  const controllerRef = useRef<AbortController | null>(null);
  useEffect(() => () => controllerRef.current?.abort(), []);
  const [signingIn, setSigningIn] = useState(false);
  const [rebinding, setRebinding] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleSignIn = async () => {
    if (!selectedSpec || signingIn) return;
    setSigningIn(true);
    setError(null);
    const controller = new AbortController();
    controllerRef.current = controller;
    try {
      const connectedId = await connectOAuthAccount(
        selectedSpec.connector_type,
        {
          project_id: projectId,
          config: effectiveConfig,
          access,
          next: oauthNext,
          ...(loginHint ? { login_hint: loginHint } : {}),
        },
        controller.signal,
      );
      const result = await apiFetch<{ accounts: ConnectedAccount[] }>(
        `/connectors/accounts?project_id=${encodeURIComponent(projectId)}`,
      );
      const connected = result.accounts.find((item) => item.id === connectedId);
      if (!connected || connected.status !== "configuring") {
        throw new Error(
          defineSourceText(
            "Could not verify the connected account. Try signing in again.",
          ),
        );
      }
      setAccountOptions(
        result.accounts.filter((item) =>
          ["active", "configuring"].includes(item.status),
        ),
      );
      onSignedIn(connected, brokenConnections.length > 0);
    } catch (reason) {
      if (!controller.signal.aborted) {
        setError(
          reason instanceof Error
            ? reason.message
            : defineSourceText("Sign-in failed. Try again."),
        );
      }
    } finally {
      setSigningIn(false);
    }
  };

  const rebindBroken = async (accountId: string) => {
    if (!accountId || brokenConnections.length === 0) return;
    setRebinding(true);
    setError(null);
    try {
      await Promise.all(
        brokenConnections.map((conn) =>
          apiFetch(`/connectors/${encodeURIComponent(conn.id)}/account`, {
            method: "POST",
            body: JSON.stringify({ account_id: accountId }),
          }),
        ),
      );
      onRebound?.();
      onClose();
    } catch (reason) {
      setError(
        reason instanceof Error
          ? reason.message
          : defineSourceText("Could not switch connections."),
      );
    } finally {
      setRebinding(false);
    }
  };

  return {
    signingIn,
    rebinding,
    signInError: error,
    clearSignInError: () => setError(null),
    handleSignIn,
    cancelSignIn: () => controllerRef.current?.abort(),
    rebindBroken,
  };
}
