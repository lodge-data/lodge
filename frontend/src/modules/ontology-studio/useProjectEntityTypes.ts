import { useEffect, useState } from "react";

import { extractErrorMessage } from "@/api/response";
import { defineSourceText } from "@/lib/i18n";
import type { EntityTypeDetail } from "./schemaApi";
import { listEntityTypes } from "./schemaApi";

interface ProjectEntityTypes {
  rows: EntityTypeDetail[];
  loading: boolean;
  error: string | null;
}

const IDLE: ProjectEntityTypes = { rows: [], loading: false, error: null };
const LOADING: ProjectEntityTypes = { rows: [], loading: true, error: null };

/**
 * Every kind of ``projectId``, deprecated ones included, read on that
 * project's Main. A null ``projectId`` reads nothing.
 */
export function useProjectEntityTypes(
  projectId: string | null,
): ProjectEntityTypes {
  const [result, setResult] = useState<{
    projectId: string;
    rows: EntityTypeDetail[];
    error: string | null;
  } | null>(null);
  useEffect(() => {
    if (!projectId) return;
    const controller = new AbortController();
    listEntityTypes(projectId, controller.signal)
      .then((rows) => {
        if (!controller.signal.aborted)
          setResult({ projectId, rows, error: null });
      })
      .catch((cause: unknown) => {
        if (controller.signal.aborted) return;
        setResult({
          projectId,
          rows: [],
          error: extractErrorMessage(
            cause,
            defineSourceText("Failed to load kinds"),
          ),
        });
      });
    return () => controller.abort();
  }, [projectId]);
  if (!projectId) return IDLE;
  if (result?.projectId !== projectId) return LOADING;
  return { rows: result.rows, loading: false, error: result.error };
}
