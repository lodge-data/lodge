import { useCallback, useEffect, useState } from "react";

import { defineSourceText } from "@/lib/i18n";
import { fetchSetupState, type ProjectSetupState } from "./api";

export interface ProjectSetupHandle {
  setup: ProjectSetupState | null;
  error: string | null;
  /** Replace the state with a fresh server answer (PUT responses). */
  apply: (next: ProjectSetupState) => void;
  refresh: () => void;
}

// Keep the page, home, and navigation in sync, including failed refreshes.
const listeners = new Set<
  (projectId: string, next: ProjectSetupState | null, error: string | null) => void
>();

function publish(next: ProjectSetupState) {
  listeners.forEach((listener) => listener(next.project_id, next, null));
}

function publishError(projectId: string, error: string) {
  listeners.forEach((listener) => listener(projectId, null, error));
}

/** Setup state for one project. ``null`` until the first answer lands, so
 * callers can render skeletons and never flash "incomplete" at a project that
 * is already finished. */
export function useProjectSetup(
  projectId: string | null | undefined,
  live = false,
): ProjectSetupHandle {
  const [setup, setSetup] = useState<ProjectSetupState | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    setSetup(null);
    setError(null);
  }, [projectId]);

  useEffect(() => {
    if (!projectId || !live) return;
    const refreshIfVisible = () => {
      if (!document.hidden) setAttempt((n) => n + 1);
    };
    const timer = window.setInterval(refreshIfVisible, 15_000);
    document.addEventListener("visibilitychange", refreshIfVisible);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", refreshIfVisible);
    };
  }, [projectId, live]);

  useEffect(() => {
    if (!projectId) return;
    const listener = (id: string, next: ProjectSetupState | null, message: string | null) => {
      if (id !== projectId) return;
      if (next) setSetup(next);
      setError(message);
    };
    listeners.add(listener);
    return () => {
      listeners.delete(listener);
    };
  }, [projectId]);

  useEffect(() => {
    if (!projectId) return;
    const controller = new AbortController();
    fetchSetupState(projectId, controller.signal)
      .then((next) => {
        if (controller.signal.aborted) return;
        setError(null);
        publish(next);
        setSetup(next);
      })
      .catch((cause: unknown) => {
        if (controller.signal.aborted) return;
        const message = cause instanceof Error
          ? cause.message
          : defineSourceText("Failed to load setup");
        setError(message);
        publishError(projectId, message);
      });
    return () => controller.abort();
  }, [projectId, attempt]);

  const apply = useCallback((next: ProjectSetupState) => {
    setSetup(next);
    publish(next);
  }, []);
  const refresh = useCallback(() => setAttempt((n) => n + 1), []);
  return { setup, error, apply, refresh };
}
