import { useEffect, useState } from "react";

import { extractErrorMessage } from "@/api/response";
import { defineSourceText } from "@/lib/i18n";

import { libraryApi, type FolderOut } from "./api";

export interface CreateDestination {
  /** The resolved folder; null while it loads. */
  folder: FolderOut | null;
  /** A rejection keeps the folder picker open with the error. */
  setFolder: (folder: FolderOut) => void | Promise<void>;
  error: string;
}

/**
 * Where a new item will land. Starts in ``initialFolder`` (the folder the
 * person is browsing) or the project root, and falls back to the root when
 * that folder is no longer available.
 */
export function useCreateDestination(
  projectId: string | undefined,
  initialFolder?: string | null,
  enabled = true,
): CreateDestination {
  const [folder, setFolder] = useState<FolderOut | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    if (!enabled || !projectId) return;
    let active = true;
    setFolder(null);
    setError("");
    const start = initialFolder || "root";
    libraryApi
      .folder(projectId, start)
      .catch((cause: unknown) =>
        start === "root"
          ? Promise.reject(cause)
          : libraryApi.folder(projectId, "root"),
      )
      .then(
        (resolved) => {
          if (active) setFolder(resolved);
        },
        (cause: unknown) => {
          if (active)
            setError(
              extractErrorMessage(
                cause,
                defineSourceText("Could not load folders"),
              ),
            );
        },
      );
    return () => {
      active = false;
    };
  }, [projectId, initialFolder, enabled]);
  return { folder, setFolder, error };
}
