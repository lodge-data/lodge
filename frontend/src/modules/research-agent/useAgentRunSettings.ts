import { useCallback, useEffect, useRef, useState } from "react";

import { AUTH_BOUNDARY_EVENT } from "@/lib/authBoundary";

import { apiFetch } from "@/api/client";
import { defineText } from "@/lib/i18n";
import type { LocalizedText } from "@/lib/i18n";

/**
 * Per-operator agent run settings: how much the agent asks before it
 * writes, and which model drives it.
 *
 * Held client-side and persisted to localStorage rather than on the
 * conversation. These are a property of how *you* want to work right
 * now, not of the conversation, so they should follow you into the next
 * thread the way an editor's mode selector does. Persisting them
 * server-side would also mean a migration and a policy question about
 * whose choice wins on a shared conversation; neither is worth it for a
 * composer control.
 */

export type PermissionMode = "plan" | "approve" | "auto";

export interface AgentModelOption {
  provider: string;
  model_id: string;
  display_name: string;
  context_window: number | null;
  supports_vision: boolean;
  is_default: boolean;
  /** Who pays for a run on it in this organization: Lodge's credits
   *  (``included``), the organization's own provider key (``own_key``), or
   *  nothing, so a run would be refused (``unavailable``). */
  funding: "included" | "own_key" | "unavailable";
}

export const PERMISSION_MODES: {
  value: PermissionMode;
  label: LocalizedText;
  description: LocalizedText;
}[] = [
  {
    value: "plan",
    label: defineText("Plan"),
    description: defineText(
      "Reads only. Describes changes without making them.",
    ),
  },
  {
    value: "approve",
    label: defineText("Approve"),
    description: defineText(
      "Shows each change and waits for you before applying it.",
    ),
  },
  {
    value: "auto",
    label: defineText("Auto"),
    description: defineText("Applies changes without asking."),
  },
];

const MODE_KEY = "lodge.agent.permissionMode";
const MODEL_KEY = "lodge.agent.modelId";

function readStoredMode(): PermissionMode {
  if (typeof window === "undefined") return "auto";
  const stored = window.localStorage.getItem(MODE_KEY);
  // Anything unrecognised falls back to the chat default. A corrupted or
  // stale value must not prevent the composer from sending.
  return stored === "plan" || stored === "auto" || stored === "approve"
    ? stored
    : "auto";
}

/**
 * The remembered model choice, if this organization can still run it. The
 * choice is stored per browser, not per organization, so a model picked in one
 * organization can be missing here or one nothing here can pay for. Either way
 * the run falls back to the organization's default.
 */
export function usableStoredModel(
  rows: AgentModelOption[],
  stored: string | null,
): string | null {
  const usable = rows.some(
    (row) =>
      `${row.provider}:${row.model_id}` === stored && row.funding !== "unavailable",
  );
  return usable ? stored : null;
}

/**
 * The same settings, read outside React.
 *
 * The request builder lives in useResearchStream, several components
 * away from the composer. Reading the persisted value there keeps
 * localStorage the single source of truth instead of threading two
 * copies of the state through props that could disagree.
 */
export function readAgentRunSettings(): {
  permissionMode: PermissionMode;
  modelId: string | null;
} {
  return {
    permissionMode: readStoredMode(),
    modelId:
      typeof window === "undefined"
        ? null
        : window.localStorage.getItem(MODEL_KEY),
  };
}

export function useAgentRunSettings() {
  const [permissionMode, setPermissionModeState] =
    useState<PermissionMode>(readStoredMode);
  const [models, setModels] = useState<AgentModelOption[]>([]);
  const [modelId, setModelIdState] = useState<string | null>(() =>
    typeof window === "undefined"
      ? null
      : window.localStorage.getItem(MODEL_KEY),
  );

  const modelRequest = useRef<AbortController | null>(null);
  const refreshModels = useCallback(async () => {
    modelRequest.current?.abort();
    const request = new AbortController();
    modelRequest.current = request;
    setModels([]);
    try {
      const rows = await apiFetch<AgentModelOption[]>("/research/models", { signal: request.signal });
      if (request.signal.aborted) return;
      setModels(rows);
      const selected = usableStoredModel(rows, window.localStorage.getItem(MODEL_KEY));
      if (!selected) window.localStorage.removeItem(MODEL_KEY);
      setModelIdState(selected);
    } catch {
      if (request.signal.aborted) return;
      // No model is advertised or submitted until availability can be verified.
      window.localStorage.removeItem(MODEL_KEY);
      setModelIdState(null);
      setModels([]);
    }
  }, []);

  useEffect(() => {
    const pendingRequest = modelRequest;
    void refreshModels();
    const refresh = () => { void refreshModels(); };
    const authChanged = () => {
      window.localStorage.removeItem(MODEL_KEY);
      setModelIdState(null);
      void refreshModels();
    };
    window.addEventListener("focus", refresh);
    window.addEventListener(AUTH_BOUNDARY_EVENT, authChanged);
    return () => {
      pendingRequest.current?.abort();
      window.removeEventListener("focus", refresh);
      window.removeEventListener(AUTH_BOUNDARY_EVENT, authChanged);
    };
  }, [refreshModels]);

  const setPermissionMode = useCallback((next: PermissionMode) => {
    setPermissionModeState(next);
    if (typeof window !== "undefined") {
      window.localStorage.setItem(MODE_KEY, next);
    }
  }, []);

  const setModelId = useCallback((next: string | null) => {
    setModelIdState(next);
    if (typeof window === "undefined") return;
    if (next) window.localStorage.setItem(MODEL_KEY, next);
    else window.localStorage.removeItem(MODEL_KEY);
  }, []);

  const activeModel = models.find((row) => `${row.provider}:${row.model_id}` === modelId) ?? null;
  const defaultModel = models.find((row) => row.is_default) ?? null;

  return {
    permissionMode,
    setPermissionMode,
    models,
    modelId,
    setModelId,
    refreshModels,
    /** What the picker shows: the explicit choice, else the server default. */
    modelLabel:
      activeModel?.display_name ??
      defaultModel?.display_name ??
      "Default model",
  };
}
