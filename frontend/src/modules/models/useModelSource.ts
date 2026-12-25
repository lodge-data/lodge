import { useCallback, useEffect, useRef, useState } from "react";
import { defineSourceText } from "@/lib/i18n";
import {
  fetchModelSource,
  isRevisionConflict,
  startModelSource,
  unverifiableBaseRevision,
  type ModelSource,
} from "./modelSourceApi";
import { useBundleJob } from "./useBundleJob";

/** Load and initialize source; editing and saving belong to the shared VS Code session. */
export function useModelSource(modelId: string) {
  const [source, setSource] = useState<ModelSource | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // Set when the saved draft cannot be opened because its base version is withheld.
  const [blockedRevision, setBlockedRevision] = useState<number | null>(null);
  const [reloadCount, setReloadCount] = useState(0);
  // Starting from a version reads its whole bundle as a job the user can watch and stop.
  const startJob = useBundleJob();
  const { track: trackStart, reset: resetStart } = startJob;
  const inFlight = useRef(false);
  const generation = useRef(0);
  const current = useRef(source);
  current.current = source;

  useEffect(() => {
    const controller = new AbortController();
    generation.current += 1;
    setSource(null);
    setLoading(true);
    setError(null);
    setBlockedRevision(null);
    void fetchModelSource(modelId, controller.signal)
      .then((next) => {
        if (!controller.signal.aborted) setSource(next);
      })
      .catch((reason: unknown) => {
        if (controller.signal.aborted) return;
        const blocked = unverifiableBaseRevision(reason);
        if (blocked !== null) setBlockedRevision(blocked);
        else
          setError(
            reason instanceof Error
              ? reason.message
              : defineSourceText("Request failed"),
          );
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => {
      controller.abort();
      generation.current += 1;
    };
  }, [modelId, reloadCount]);

  const start = useCallback(
    async (origin: { versionId: string } | { template: true }) => {
      if (inFlight.current) return false;
      const ownGeneration = generation.current;
      inFlight.current = true;
      setBusy(true);
      setError(null);
      try {
        const next = await startModelSource(
          modelId,
          origin,
          current.current?.revision ?? blockedRevision ?? 0,
          trackStart,
        );
        if (generation.current === ownGeneration) {
          setSource(next);
          setBlockedRevision(null);
        }
        return generation.current === ownGeneration;
      } catch (reason) {
        if (generation.current !== ownGeneration) return false;
        if (isRevisionConflict(reason)) {
          try {
            const next = await fetchModelSource(modelId);
            if (generation.current === ownGeneration) setSource(next);
          } catch (reloadError) {
            if (generation.current === ownGeneration)
              setError(
                reloadError instanceof Error
                  ? reloadError.message
                  : defineSourceText("Request failed"),
              );
            return false;
          }
        }
        setError(
          reason instanceof Error
            ? reason.message
            : defineSourceText("Request failed"),
        );
        return false;
      } finally {
        if (generation.current === ownGeneration) {
          inFlight.current = false;
          setBusy(false);
          resetStart();
        }
      }
    },
    [modelId, blockedRevision, trackStart, resetStart],
  );

  return {
    source,
    loading,
    busy,
    error,
    blockedRevision,
    start,
    startJob,
    reload: () => setReloadCount((value) => value + 1),
    adopt: (next: ModelSource) => {
      setSource(next);
      setError(null);
    },
  };
}
