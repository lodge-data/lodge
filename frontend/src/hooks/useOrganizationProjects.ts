import { useEffect, useMemo, useState } from "react";

import { apiFetch } from "@/api/client";
import { extractErrorMessage } from "@/api/response";
import { defineSourceText } from "@/lib/i18n";
import type { Project } from "./useActiveProject";

export interface OrganizationProject {
  id: string;
  name: string;
}

interface OrganizationProjects {
  /** Other projects of the same organization where the caller holds the capability, by name. */
  projects: OrganizationProject[];
  /** Names of every listed project of the organization, this one included. */
  names: Map<string, string>;
  loading: boolean;
  error: string | null;
}

/**
 * The projects a cross-project choice can name: other projects of the
 * organization that owns ``projectId``, where the caller holds ``capability``.
 * The server checks the same capability again on save.
 */
export function useOrganizationProjects(
  projectId: string,
  capability: string,
  enabled = true,
): OrganizationProjects {
  const [result, setResult] = useState<{
    rows: Project[];
    error: string | null;
  } | null>(null);

  useEffect(() => {
    if (!enabled) return;
    const controller = new AbortController();
    apiFetch<Project[]>("/projects", { signal: controller.signal })
      .then((rows) => {
        if (!controller.signal.aborted) setResult({ rows, error: null });
      })
      .catch((cause: unknown) => {
        if (controller.signal.aborted) return;
        setResult({
          rows: [],
          error: extractErrorMessage(cause, defineSourceText("Failed to load projects")),
        });
      });
    return () => controller.abort();
  }, [enabled]);

  return useMemo(() => {
    const rows = result?.rows ?? [];
    const home = rows.find((row) => row.id === projectId);
    const sameOrganization = home?.tenant_id
      ? rows.filter((row) => row.tenant_id === home.tenant_id)
      : [];
    return {
      projects: sameOrganization
        .filter(
          (row) =>
            row.id !== projectId &&
            (row.effective_capabilities ?? []).includes(capability),
        )
        .map((row) => ({ id: row.id, name: row.name }))
        .sort((left, right) => left.name.localeCompare(right.name)),
      names: new Map(sameOrganization.map((row) => [row.id, row.name])),
      loading: enabled && result === null,
      error: result?.error ?? null,
    };
  }, [capability, enabled, projectId, result]);
}
