import { useEffect, useMemo, useRef, useState } from "react";
import { defineSourceText } from "@/lib/i18n";
import { pollAppIdeSessionReady } from "@/modules/app-workspace/appIdeReadiness";
import {
  AppIdeSessionCoordinator,
  type ActiveAppIdeSession,
} from "@/modules/app-workspace/appIdeSessionCoordinator";
import {
  closeModelIdeSession,
  createModelIdeSession,
  readModelIdeSession,
  saveModelIdeSession,
} from "./modelIdeApi";

/** Keep the shared editor lease alive; file snapshots always name its exact session. */
export function useModelIdeSession(modelId: string, revision: number) {
  const revisionRef = useRef(revision);
  revisionRef.current = revision;
  const coordinator = useMemo(
    () =>
      new AppIdeSessionCoordinator(
        (id) => createModelIdeSession(id, revisionRef.current),
        closeModelIdeSession,
      ),
    [],
  );
  const [active, setActive] = useState<ActiveAppIdeSession | null>(null);
  const [ready, setReady] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [generation, setGeneration] = useState(0);
  const [connection, setConnection] = useState(0);
  const enabled = revision > 0;

  useEffect(() => {
    if (!enabled) return;
    let live = true;
    setActive(null);
    setReady(false);
    setError(null);
    void coordinator
      .replace(modelId)
      .then((next) => {
        if (live) setActive(next);
      })
      .catch((reason: unknown) => {
        if (live)
          setError(
            reason instanceof Error
              ? reason.message
              : defineSourceText("Unable to start the editor."),
          );
      });
    return () => {
      live = false;
      void coordinator.stop();
    };
  }, [coordinator, enabled, modelId, generation]);

  useEffect(() => {
    if (!active) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setInterval> | undefined;
    setError(null);
    setReady(false);
    const fail = (reason: unknown) => {
      if (controller.signal.aborted) return;
      setReady(false);
      setError(
        reason instanceof Error
          ? reason.message
          : defineSourceText("The editor connection failed."),
      );
    };
    void pollAppIdeSessionReady({
      signal: controller.signal,
      read: (signal) =>
        readModelIdeSession(active.workspaceId, active.session.id, signal),
    })
      .then(() => {
        if (controller.signal.aborted) return;
        setReady(true);
        timer = setInterval(() => {
          void readModelIdeSession(
            active.workspaceId,
            active.session.id,
            controller.signal,
          )
            .then((status) => {
              if (
                !controller.signal.aborted &&
                (status.status !== "active" || !status.ready)
              ) {
                throw new Error(
                  defineSourceText(
                    "The editor session ended. Reopen it to continue.",
                  ),
                );
              }
            })
            .catch(fail);
        }, 30_000);
      })
      .catch(fail);
    return () => {
      controller.abort();
      clearInterval(timer);
    };
  }, [active, connection]);

  return {
    session: active?.workspaceId === modelId ? active.session : null,
    ready,
    error,
    retry: () => setConnection((value) => value + 1),
    reopen: () => setGeneration((value) => value + 1),
    frameError: () => {
      setReady(false);
      setError(defineSourceText("The editor could not be loaded."));
    },
    save: async () => {
      if (!active || active.workspaceId !== modelId || !ready) {
        throw new Error(
          defineSourceText("Wait for the editor to finish opening."),
        );
      }
      const source = await saveModelIdeSession(
        active.workspaceId,
        active.session.id,
      );
      return source;
    },
  };
}
