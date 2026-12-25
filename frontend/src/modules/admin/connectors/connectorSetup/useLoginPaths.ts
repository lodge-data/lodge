import { useEffect, useState } from "react";

import { apiFetch } from "@/api/client";

/** One saved item as the server looked it up: its name, and where it lives. */
export interface ItemPath {
  found: boolean;
  name?: string;
  kind?: "folder" | "file" | "drive";
  /** What holds it: Drive folders from My Drive down, or a workspace or site. */
  path?: string[];
  url?: string | null;
}

/**
 * Names (and, for Drive, folder paths) for every item a login and this
 * project's sources store, looked up so an id is never shown. Picks saved
 * before names were stored keep only ids.
 */
export function useLoginPaths(
  accountId: string | null | undefined,
  projectId: string,
  connectorType: string | undefined,
  /** Look up only this source's items, not every source on the login. */
  connectorId?: string,
): { paths: Record<string, ItemPath>; loading: boolean; error: string | null } {
  // The server answers with no names for providers it cannot name.
  const enabled = Boolean(accountId) && Boolean(connectorType);
  const [state, setState] = useState<{
    key: string;
    paths: Record<string, ItemPath>;
    error: string | null;
  } | null>(null);
  const key = `${accountId}:${projectId}:${connectorId ?? ""}`;

  useEffect(() => {
    if (!enabled) return;
    let live = true;
    apiFetch<{ paths: Record<string, ItemPath> }>(
      `/connectors/accounts/${accountId}/paths?project_id=${encodeURIComponent(projectId)}${
        connectorId ? `&connector_id=${encodeURIComponent(connectorId)}` : ""
      }`,
    )
      .then((data) => live && setState({ key, paths: data.paths, error: null }))
      .catch(
        (reason: unknown) =>
          live &&
          setState({
            key,
            paths: {},
            error: reason instanceof Error ? reason.message : String(reason),
          }),
      );
    return () => {
      live = false;
    };
  }, [enabled, accountId, projectId, connectorId, key]);

  if (!enabled) return { paths: {}, loading: false, error: null };
  const current = state?.key === key ? state : null;
  return {
    paths: current?.paths ?? {},
    loading: current === null,
    error: current?.error ?? null,
  };
}
