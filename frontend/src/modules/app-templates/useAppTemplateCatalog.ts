import { useCallback, useState } from "react";

import { extractErrorMessage } from "@/api/response";
import { usePolledFetch } from "@/hooks/usePolledFetch";
import { defineSourceText } from "@/lib/i18n";

import {
  listAppTemplateInstalls,
  listAppTemplates,
  type AppTemplate,
  type AppTemplateInstallSummary,
} from "./api";

/** Rejects with the API's readable message, the text the store shows. */
export async function withReadableError<T>(load: Promise<T>): Promise<T> {
  try {
    return await load;
  } catch (failure) {
    throw new Error(
      extractErrorMessage(failure, defineSourceText("Unknown error")),
    );
  }
}

/** ``load`` under ``key``, with a retry that refetches and shows it loading;
 *  a ``null`` key skips the load. */
function useRetryableLoad<T>(
  key: string | null,
  load: (signal: AbortSignal) => Promise<T>,
): { data: T | null; error: string | null; retry: () => void } {
  const [attempt, setAttempt] = useState(0);
  const { data, error } = usePolledFetch(
    key === null ? null : `${key}:${attempt}`,
    (signal) => withReadableError(load(signal)),
    null,
  );
  const retry = useCallback(() => setAttempt((value) => value + 1), []);
  return { data, error, retry };
}

/** The templates installable into ``projectId``; ``null`` skips the load. */
export function useAppTemplateCatalog(projectId: string | null): {
  templates: AppTemplate[] | null;
  error: string | null;
  retry: () => void;
} {
  const { data, error, retry } = useRetryableLoad(projectId, (signal) =>
    listAppTemplates(projectId ?? "", signal),
  );
  return { templates: data, error, retry };
}

/** The project's template installs, or only ``appWorkspaceId``'s; a ``null``
 *  project skips the load. */
export function useAppTemplateInstalls(
  projectId: string | null,
  appWorkspaceId: string | null = null,
): {
  installs: AppTemplateInstallSummary[] | null;
  error: string | null;
  reload: () => void;
} {
  const { data, error, retry } = useRetryableLoad(
    projectId === null ? null : `${projectId}:installs:${appWorkspaceId ?? ""}`,
    (signal) =>
      listAppTemplateInstalls(projectId ?? "", appWorkspaceId, signal),
  );
  return { installs: data, error, reload: retry };
}
