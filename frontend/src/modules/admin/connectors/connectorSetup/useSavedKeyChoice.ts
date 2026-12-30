import { useEffect, useMemo, useState } from "react";
import { apiFetch } from "@/api/client";
import type { ConnectorTypeSpec } from "@/api/types";
import type { ProjectConnection } from "@/modules/connections/useProjectConnections";
import type { ConnectedAccount } from "./types";

/** A connection in the project whose saved key a new one can reuse. */
export type SavedKeySource = Pick<
  ProjectConnection,
  "id" | "connector_type" | "display_name" | "status" | "account_id" | "config_json"
>;

export type SavedKeyLoad = "idle" | "loading" | "ready" | "error";

export interface SavedKeyChoice {
  /** Same-type connections the person may reuse the key of, by name. */
  candidates: SavedKeySource[];
  /** The connection whose key to reuse, or "" to type a key. */
  reuseId: string;
  setReuseId: (id: string) => void;
  reusedSource: SavedKeySource | undefined;
  /** The shared login the reused key lives on, when it has one. */
  reusedAccount: ConnectedAccount | undefined;
  load: SavedKeyLoad;
}

export function takesKey(spec: ConnectorTypeSpec | null): boolean {
  return Boolean(
    spec &&
      !spec.supports_oauth &&
      Object.keys(spec.credentials_schema.properties ?? {}).length > 0,
  );
}

function keyIsRequired(spec: ConnectorTypeSpec | null): boolean {
  return (spec?.credentials_schema.required?.length ?? 0) > 0;
}

/** A source is reusable when it is active and, if it signs in through a
 *  shared login, that login is one this person may use for this step. */
export function reusableSources(
  sources: SavedKeySource[],
  connectorType: string,
  accountOptions: ConnectedAccount[],
): SavedKeySource[] {
  const usableAccounts = new Set(accountOptions.map((account) => account.id));
  return sources
    .filter(
      (source) =>
        source.connector_type === connectorType &&
        source.status === "active" &&
        (!source.account_id || usableAccounts.has(source.account_id)),
    )
    .sort((left, right) => left.display_name.localeCompare(right.display_name));
}

export function useSavedKeyChoice(
  projectId: string,
  spec: ConnectorTypeSpec | null,
  accountOptions: ConnectedAccount[],
  accountsReady: boolean,
): SavedKeyChoice {
  const connectorType = spec && takesKey(spec) ? spec.connector_type : null;
  const required = keyIsRequired(spec);
  const [sources, setSources] = useState<SavedKeySource[]>([]);
  const [load, setLoad] = useState<SavedKeyLoad>("idle");
  const [chosenId, setChosenId] = useState("");
  // "" until the person (or the one-candidate default) has chosen for this
  // project and connector type, so a later reload never overrides a choice.
  const [choiceScope, setChoiceScope] = useState("");
  const scope = `${projectId}:${connectorType ?? ""}`;

  useEffect(() => {
    setSources([]);
    setChosenId("");
    setChoiceScope("");
    if (!projectId || !connectorType) {
      setLoad("idle");
      return;
    }
    const controller = new AbortController();
    setLoad("loading");
    apiFetch<SavedKeySource[]>(
      `/connectors?project_id=${encodeURIComponent(projectId)}`,
      { signal: controller.signal },
    )
      .then((rows) => {
        if (controller.signal.aborted) return;
        setSources(rows);
        setLoad("ready");
      })
      .catch(() => {
        if (!controller.signal.aborted) setLoad("error");
      });
    return () => controller.abort();
  }, [projectId, connectorType]);

  const candidates = useMemo(
    () =>
      connectorType
        ? reusableSources(sources, connectorType, accountOptions)
        : [],
    [sources, connectorType, accountOptions],
  );

  // With exactly one saved key for a type that needs one, start on it. The
  // choice stays visible and the person can switch to typing a key.
  useEffect(() => {
    if (choiceScope === scope || load !== "ready" || !accountsReady) return;
    setChoiceScope(scope);
    if (required && candidates.length === 1) setChosenId(candidates[0].id);
  }, [accountsReady, candidates, choiceScope, load, required, scope]);

  const reuseId = candidates.some((source) => source.id === chosenId)
    ? chosenId
    : "";
  const reusedSource = candidates.find((source) => source.id === reuseId);
  const reusedAccount = reusedSource?.account_id
    ? accountOptions.find((account) => account.id === reusedSource.account_id)
    : undefined;
  return {
    candidates,
    reuseId,
    setReuseId: (id: string) => {
      setChoiceScope(scope);
      setChosenId(id);
    },
    reusedSource,
    reusedAccount,
    load,
  };
}
